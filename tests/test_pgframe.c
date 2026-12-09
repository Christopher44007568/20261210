#include "pgframe/pgframe.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PGF_TEST_PROTOCOL_30 UINT32_C(0x00030000)
#define PGF_TEST_SSL_CODE UINT32_C(0x04d2162f)
#define PGF_TEST_GSS_CODE UINT32_C(0x04d21630)
#define PGF_TEST_CANCEL_CODE UINT32_C(0x04d2162e)

static int g_checks;
static int g_failures;

#define CHECK(condition)                                                      \
    do {                                                                      \
        ++g_checks;                                                           \
        if (!(condition)) {                                                   \
            ++g_failures;                                                     \
            printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #condition);    \
        }                                                                     \
    } while (0)

#define CHECK_EQ(actual, expected)                                             \
    do {                                                                      \
        long long actual_value_ = (long long)(actual);                        \
        long long expected_value_ = (long long)(expected);                     \
        ++g_checks;                                                           \
        if (actual_value_ != expected_value_) {                               \
            ++g_failures;                                                     \
            printf("  FAIL %s:%d: %s = %lld, expected %lld\n", __FILE__,      \
                   __LINE__, #actual, actual_value_, expected_value_);         \
        }                                                                     \
    } while (0)

#define CHECK_STR(actual, expected)                                            \
    do {                                                                      \
        const char *actual_value_ = (actual);                                 \
        const char *expected_value_ = (expected);                             \
        ++g_checks;                                                           \
        if (strcmp(actual_value_ ? actual_value_ : "", expected_value_) != 0) {\
            ++g_failures;                                                     \
            printf("  FAIL %s:%d: %s = \"%s\", expected \"%s\"\n", __FILE__,  \
                   __LINE__, #actual, actual_value_ ? actual_value_ : "(null)",\
                   expected_value_);                                          \
        }                                                                     \
    } while (0)

typedef struct buffer {
    uint8_t *data;
    size_t length;
    size_t capacity;
} Buffer;

static void buffer_init(Buffer *buffer, size_t capacity) {
    buffer->capacity = capacity == 0 ? 64 : capacity;
    buffer->data = malloc(buffer->capacity);
    if (buffer->data == NULL) {
        fprintf(stderr, "out of memory\n");
        exit(2);
    }
    buffer->length = 0;
}

static void buffer_free(Buffer *buffer) {
    free(buffer->data);
    memset(buffer, 0, sizeof(*buffer));
}

static void buffer_reserve(Buffer *buffer, size_t extra) {
    if (buffer->length + extra <= buffer->capacity) {
        return;
    }
    size_t capacity = buffer->capacity == 0 ? 64 : buffer->capacity;
    while (capacity < buffer->length + extra) {
        capacity *= 2;
    }
    uint8_t *data = realloc(buffer->data, capacity);
    if (data == NULL) {
        fprintf(stderr, "out of memory\n");
        exit(2);
    }
    buffer->data = data;
    buffer->capacity = capacity;
}

static void buffer_put(Buffer *buffer, const void *data, size_t length) {
    buffer_reserve(buffer, length);
    memcpy(buffer->data + buffer->length, data, length);
    buffer->length += length;
}

static void buffer_u8(Buffer *buffer, uint8_t value) {
    buffer_put(buffer, &value, 1);
}

static void buffer_u16(Buffer *buffer, uint16_t value) {
    uint8_t bytes[2] = {(uint8_t)(value >> 8), (uint8_t)value};
    buffer_put(buffer, bytes, sizeof(bytes));
}

static void buffer_u32(Buffer *buffer, uint32_t value) {
    uint8_t bytes[4] = {(uint8_t)(value >> 24), (uint8_t)(value >> 16),
                        (uint8_t)(value >> 8), (uint8_t)value};
    buffer_put(buffer, bytes, sizeof(bytes));
}

static void buffer_i32(Buffer *buffer, int32_t value) {
    buffer_u32(buffer, (uint32_t)value);
}

static void buffer_cstring(Buffer *buffer, const char *text) {
    buffer_put(buffer, text, strlen(text) + 1);
}

static void buffer_patch_u32(Buffer *buffer, size_t offset, uint32_t value) {
    uint8_t bytes[4] = {(uint8_t)(value >> 24), (uint8_t)(value >> 16),
                        (uint8_t)(value >> 8), (uint8_t)value};
    memcpy(buffer->data + offset, bytes, sizeof(bytes));
}

static void buffer_frame(Buffer *buffer, uint8_t type, const void *payload,
                         size_t payload_length) {
    buffer_u8(buffer, type);
    buffer_u32(buffer, (uint32_t)(payload_length + 4));
    if (payload_length != 0) {
        buffer_put(buffer, payload, payload_length);
    }
}

static void buffer_cstring_frame(Buffer *buffer, uint8_t type,
                                 const char *text) {
    Buffer payload;
    buffer_init(&payload, strlen(text) + 1);
    buffer_cstring(&payload, text);
    buffer_frame(buffer, type, payload.data, payload.length);
    buffer_free(&payload);
}

static size_t buffer_startup(Buffer *buffer, const char *user,
                             const char *database, const char *replication) {
    size_t start = buffer->length;
    buffer_u32(buffer, 0);
    buffer_u32(buffer, PGF_TEST_PROTOCOL_30);
    if (user != NULL) {
        buffer_cstring(buffer, "user");
        buffer_cstring(buffer, user);
    }
    if (database != NULL) {
        buffer_cstring(buffer, "database");
        buffer_cstring(buffer, database);
    }
    if (replication != NULL) {
        buffer_cstring(buffer, "replication");
        buffer_cstring(buffer, replication);
    }
    uint32_t total = (uint32_t)(buffer->length - start);
    buffer_patch_u32(buffer, start, total);
    return total;
}

static size_t buffer_special(Buffer *buffer, uint32_t code,
                            const void *extra, size_t extra_length) {
    size_t start = buffer->length;
    buffer_u32(buffer, 0);
    buffer_u32(buffer, code);
    if (extra_length != 0) {
        buffer_put(buffer, extra, extra_length);
    }
    uint32_t total = (uint32_t)(buffer->length - start);
    buffer_patch_u32(buffer, start, total);
    return total;
}

#define MAX_RECORDED_FRAMES 256

typedef struct recorder {
    pgf_frame_info frames[MAX_RECORDED_FRAMES];
    size_t frame_count;
    uint64_t payload_total;
    size_t payload_chunks;
    uint32_t checksum;
} Recorder;

static Recorder recorder;

static uint32_t fnv1a_update(const uint8_t *data, size_t length,
                             uint32_t hash) {
    for (size_t index = 0; index < length; ++index) {
        hash ^= data[index];
        hash *= UINT32_C(16777619);
    }
    return hash;
}

static void on_frame(pgf_session *session, const pgf_frame_info *frame,
                     void *user) {
    (void)session;
    Recorder *record = user;
    if (record->frame_count < MAX_RECORDED_FRAMES) {
        record->frames[record->frame_count++] = *frame;
    }
}

static void on_payload(pgf_session *session, const pgf_frame_info *frame,
                       const uint8_t *data, size_t length, void *user) {
    (void)session;
    (void)frame;
    Recorder *record = user;
    record->payload_total += length;
    ++record->payload_chunks;
    record->checksum = fnv1a_update(data, length, record->checksum);
}

static void recorder_reset(void) {
    memset(&recorder, 0, sizeof(recorder));
    recorder.checksum = UINT32_C(2166136261);
}

static pgf_session *test_session(void) {
    pgf_session *session = pgf_session_new();
    CHECK(session != NULL);
    recorder_reset();
    pgf_session_set_callbacks(session, on_frame, on_payload, &recorder);
    return session;
}

static pgf_session *test_typed_session(void) {
    pgf_session *session = test_session();
    pgf_session_set_client_startup_mode(session, false);
    return session;
}

typedef enum chunk_mode {
    CHUNK_WHOLE = 0,
    CHUNK_BYTE = 1,
    CHUNK_FIXED_3 = 2,
    CHUNK_FIXED_7 = 3,
    CHUNK_RANDOM = 4
} ChunkMode;

static int feed_with_chunk_size(pgf_session *session, pgf_direction direction,
                                const uint8_t *data, size_t length,
                                size_t chunk_size) {
    for (size_t offset = 0; offset < length;) {
        size_t take = length - offset;
        if (take > chunk_size) {
            take = chunk_size;
        }
        int status = pgf_session_feed(session, direction, data + offset, take);
        if (status != PGF_OK) {
            return status;
        }
        offset += take;
    }
    return PGF_OK;
}

static int feed_mode(pgf_session *session, pgf_direction direction,
                    const uint8_t *data, size_t length, ChunkMode mode,
                    uint32_t seed) {
    uint32_t random_state = seed == 0 ? UINT32_C(123456789) : seed;
    size_t offset = 0;
    while (offset < length) {
        size_t chunk_size = 0;
        switch (mode) {
        case CHUNK_WHOLE:
            chunk_size = length - offset;
            break;
        case CHUNK_BYTE:
            chunk_size = 1;
            break;
        case CHUNK_FIXED_3:
            chunk_size = 3;
            break;
        case CHUNK_FIXED_7:
            chunk_size = 7;
            break;
        case CHUNK_RANDOM:
            random_state = random_state * UINT32_C(1664525) +
                           UINT32_C(1013904223);
            chunk_size = 1 + (random_state >> 24) % 64;
            break;
        }
        if (chunk_size > length - offset) {
            chunk_size = length - offset;
        }
        int status = pgf_session_feed(session, direction, data + offset,
                                       chunk_size);
        if (status != PGF_OK) {
            return status;
        }
        offset += chunk_size;
    }
    return PGF_OK;
}

static void expect_categories(const Recorder *record,
                             const pgf_category *expected, size_t count) {
    CHECK_EQ(record->frame_count, count);
    for (size_t index = 0; index < count && index < record->frame_count;
         ++index) {
        CHECK_EQ(record->frames[index].category, expected[index]);
    }
}

static bool same_frame_info(const pgf_frame_info *a,
                            const pgf_frame_info *b) {
    return a->direction == b->direction && a->kind == b->kind &&
           a->category == b->category && a->type == b->type &&
           a->length == b->length && a->payload_length == b->payload_length &&
           a->ordinal == b->ordinal && a->frame_offset == b->frame_offset &&
           a->payload_offset == b->payload_offset;
}

static void compare_recorder_to_base(const Recorder *base,
                                    const Recorder *actual) {
    CHECK_EQ(actual->frame_count, base->frame_count);
    for (size_t index = 0; index < base->frame_count;
         ++index) {
        if (index < actual->frame_count) {
            CHECK(same_frame_info(&base->frames[index],
                                   &actual->frames[index]));
        }
    }
    CHECK_EQ(actual->payload_total, base->payload_total);
    CHECK_EQ(actual->checksum, base->checksum);
}

static void test_startup_backend_key_ready(void) {
    printf("TEST startup/key/ready\n");
    Buffer client;
    buffer_init(&client, 256);
    buffer_startup(&client, "alice", "appdb", NULL);

    pgf_session *session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, client.data,
                              client.length),
             PGF_OK);
    CHECK_EQ(recorder.frame_count, 1);
    CHECK_EQ(recorder.frames[0].category, PGF_CAT_STARTUP);
    CHECK_EQ(recorder.frames[0].kind, PGF_FRAME_STARTUP);
    const pgf_state *state = pgf_session_state(session);
    CHECK(state->startup.seen);
    CHECK_EQ(state->startup.protocol_version, PGF_TEST_PROTOCOL_30);
    CHECK_STR(state->startup.user, "alice");
    CHECK_STR(state->startup.database, "appdb");
    CHECK_EQ(state->phase, PGF_PHASE_AUTHENTICATING);
    CHECK(!pgf_session_pending(session, PGF_DIR_CLIENT));

    Buffer server;
    buffer_init(&server, 256);
    uint32_t auth_ok = 0;
    buffer_frame(&server, 'R', &auth_ok, sizeof(auth_ok));
    uint8_t key[8] = {0, 0, 0x10, 0x26, 0x12, 0x34, 0x56, 0x78};
    buffer_frame(&server, 'K', key, sizeof(key));
    Buffer params;
    buffer_init(&params, 128);
    buffer_cstring(&params, "server_version");
    buffer_cstring(&params, "17.0");
    buffer_frame(&server, 'S', params.data, params.length);
    buffer_u8(&server, 'Z');
    buffer_u32(&server, 5);
    buffer_u8(&server, 'I');

    recorder_reset();
    pgf_session_set_callbacks(session, on_frame, on_payload, &recorder);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, server.data,
                              server.length),
             PGF_OK);
    const pgf_category expected[] = {PGF_CAT_AUTH, PGF_CAT_BACKEND_KEY,
                                     PGF_CAT_PARAMETER_STATUS,
                                     PGF_CAT_READY};
    expect_categories(&recorder, expected, 4);
    state = pgf_session_state(session);
    CHECK(state->auth_ok);
    CHECK_EQ(state->auth_type, 0);
    CHECK(state->backend_key.valid);
    CHECK_EQ(state->backend_key.pid, 4134);
    CHECK_EQ(state->backend_key.secret, 0x12345678U);
    CHECK_STR(state->server_version, "17.0");
    CHECK_EQ(state->ready, PGF_READY_IDLE);
    CHECK_EQ(state->phase, PGF_PHASE_READY);
    CHECK_EQ(state->server.frames, 4);

    pgf_session_free(session);
    buffer_free(&client);
    buffer_free(&server);
    buffer_free(&params);
}

static void test_every_cut_and_byte_chunks(void) {
    printf("TEST every cut / byte chunks\n");
    Buffer stream;
    buffer_init(&stream, 512);
    buffer_startup(&stream, "cut_user", "cut_db", NULL);
    buffer_cstring_frame(&stream, 'Q', "SELECT 1");
    uint8_t unknown_payload[10] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10};
    buffer_frame(&stream, 0x7f, unknown_payload, sizeof(unknown_payload));
    buffer_frame(&stream, 'X', NULL, 0);

    const pgf_category expected[] = {
        PGF_CAT_STARTUP, PGF_CAT_QUERY, PGF_CAT_UNKNOWN, PGF_CAT_TERMINATE};

    for (size_t cut = 0; cut <= stream.length; ++cut) {
        pgf_session *session = test_session();
        if (cut != 0) {
            CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, stream.data,
                                       cut),
                     PGF_OK);
        }
        CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT,
                                  stream.data + cut, stream.length - cut),
                 PGF_OK);
        CHECK_EQ(pgf_session_finish(session), PGF_OK);
        expect_categories(&recorder, expected, 4);
        uint64_t expected_payload = 0;
        for (size_t index = 0; index < recorder.frame_count; ++index) {
            expected_payload += recorder.frames[index].payload_length;
        }
        CHECK_EQ(recorder.payload_total, expected_payload);
        pgf_session_free(session);
    }

    pgf_session *session = test_session();
    CHECK_EQ(feed_mode(session, PGF_DIR_CLIENT, stream.data, stream.length,
                       CHUNK_BYTE, 0),
             PGF_OK);
    CHECK_EQ(pgf_session_finish(session), PGF_OK);
    expect_categories(&recorder, expected, 4);
    CHECK_STR(pgf_session_state(session)->startup.user, "cut_user");
    pgf_session_free(session);
    buffer_free(&stream);
}

static void test_unknown_types_keep_next_frame(void) {
    printf("TEST unknown types\n");
    Buffer client;
    buffer_init(&client, 256);
    uint8_t unknown_client[12] = "UNKNOWN-CL!";
    buffer_frame(&client, 0x7f, unknown_client, sizeof(unknown_client));
    buffer_cstring_frame(&client, 'Q', "SELECT 2");

    pgf_session *session = test_typed_session();
    CHECK_EQ(feed_mode(session, PGF_DIR_CLIENT, client.data, client.length,
                       CHUNK_RANDOM, 42),
             PGF_OK);
    const pgf_category expected_client[] = {PGF_CAT_UNKNOWN,
                                            PGF_CAT_QUERY};
    expect_categories(&recorder, expected_client, 2);
    CHECK_EQ(recorder.frames[0].type, 0x7f);
    CHECK_EQ(recorder.frames[0].frame_offset, 0);
    CHECK_EQ(recorder.frames[1].frame_offset, 17U);
    CHECK_EQ(pgf_session_state(session)->client.unknown_frames, 1);
    pgf_session_free(session);
    buffer_free(&client);

    Buffer server;
    buffer_init(&server, 256);
    uint8_t unknown_server[4] = {0xde, 0xad, 0xbe, 0xef};
    buffer_frame(&server, 0x99, unknown_server, sizeof(unknown_server));
    uint8_t key[8] = {0, 0, 0x04, 0, 0, 0, 0x0a, 0x0b};
    buffer_frame(&server, 'K', key, sizeof(key));
    buffer_u8(&server, 'Z');
    buffer_u32(&server, 5);
    buffer_u8(&server, 'T');

    session = test_session();
    CHECK_EQ(feed_mode(session, PGF_DIR_SERVER, server.data, server.length,
                       CHUNK_FIXED_3, 0),
             PGF_OK);
    const pgf_category expected_server[] = {PGF_CAT_UNKNOWN,
                                            PGF_CAT_BACKEND_KEY,
                                            PGF_CAT_READY};
    expect_categories(&recorder, expected_server, 3);
    const pgf_state *state = pgf_session_state(session);
    CHECK(state->backend_key.valid);
    CHECK_EQ(state->backend_key.pid, 1024);
    CHECK_EQ(state->ready, PGF_READY_IN_TRANSACTION);
    pgf_session_free(session);
    buffer_free(&server);
}

static void test_oversized_body_bounded_state(void) {
    printf("TEST oversized body\n");
    enum { PAYLOAD_LENGTH = 2 * 1024 * 1024 + 77 };
    uint8_t *payload = malloc(PAYLOAD_LENGTH);
    CHECK(payload != NULL);
    uint32_t expected_checksum = UINT32_C(2166136261);
    for (size_t index = 0; index < PAYLOAD_LENGTH; ++index) {
        payload[index] = (uint8_t)((index * 37U + (index >> 8)) & 0xff);
    }
    expected_checksum = fnv1a_update(payload, PAYLOAD_LENGTH,
                                     expected_checksum);

    Buffer stream;
    buffer_init(&stream, (size_t)PAYLOAD_LENGTH + 5);
    buffer_frame(&stream, 'd', payload, PAYLOAD_LENGTH);

    pgf_session *session = test_typed_session();
    CHECK_EQ(feed_with_chunk_size(session, PGF_DIR_CLIENT, stream.data,
                                 stream.length, 4096),
             PGF_OK);
    CHECK_EQ(pgf_session_finish(session), PGF_OK);
    CHECK_EQ(recorder.frame_count, 1);
    CHECK_EQ(recorder.frames[0].category, PGF_CAT_COPY_DATA);
    CHECK_EQ(recorder.frames[0].payload_length, PAYLOAD_LENGTH);
    CHECK_EQ(recorder.payload_total, (uint64_t)PAYLOAD_LENGTH);
    CHECK_EQ(recorder.checksum, expected_checksum);
    CHECK(pgf_session_state_bytes() < 64U * 1024U);
    CHECK(!pgf_session_pending(session, PGF_DIR_CLIENT));

    pgf_session_free(session);
    buffer_free(&stream);
    free(payload);
}

static void test_negotiation_and_cancel(void) {
    printf("TEST negotiation and cancel\n");
    Buffer ssl;
    buffer_init(&ssl, 32);
    buffer_special(&ssl, PGF_TEST_SSL_CODE, NULL, 0);

    pgf_session *session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, ssl.data, ssl.length),
             PGF_OK);
    CHECK_EQ(recorder.frames[0].category, PGF_CAT_SSL_REQUEST);
    CHECK_EQ(pgf_session_state(session)->phase, PGF_PHASE_NEGOTIATING);
    CHECK(pgf_session_pending(session, PGF_DIR_SERVER));

    uint8_t accepted = 'S';
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, &accepted, 1),
             PGF_OK);
    CHECK_EQ(recorder.frame_count, 2);
    CHECK_EQ(recorder.frames[1].category, PGF_CAT_NEGOTIATION);
    CHECK_EQ(recorder.frames[1].type, 'S');
    CHECK_EQ(pgf_session_state(session)->negotiation_byte, 'S');
    CHECK_EQ(pgf_session_state(session)->phase, PGF_PHASE_INITIAL);

    Buffer startup;
    buffer_init(&startup, 128);
    buffer_startup(&startup, "tls_user", "tls_db", NULL);
    recorder_reset();
    pgf_session_set_callbacks(session, on_frame, on_payload, &recorder);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, startup.data,
                             startup.length),
             PGF_OK);
    CHECK_EQ(recorder.frames[0].category, PGF_CAT_STARTUP);
    CHECK_STR(pgf_session_state(session)->startup.user, "tls_user");
    pgf_session_free(session);
    buffer_free(&ssl);
    buffer_free(&startup);

    Buffer cancel;
    buffer_init(&cancel, 32);
    uint8_t cancel_key[8] = {0, 0, 0x03, 0x01, 0xde, 0xad, 0xbe, 0xef};
    buffer_special(&cancel, PGF_TEST_CANCEL_CODE, cancel_key,
                   sizeof(cancel_key));
    session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, cancel.data,
                              cancel.length),
             PGF_OK);
    const pgf_state *state = pgf_session_state(session);
    CHECK_EQ(recorder.frames[0].category, PGF_CAT_CANCEL_REQUEST);
    CHECK_EQ(state->phase, PGF_PHASE_CANCELLED);
    CHECK(state->cancel_key.valid);
    CHECK_EQ(state->cancel_key.pid, 769);
    CHECK_EQ(state->cancel_key.secret, 0xdeadbeefU);
    pgf_session_free(session);
    buffer_free(&cancel);

    Buffer gss;
    buffer_init(&gss, 16);
    buffer_special(&gss, PGF_TEST_GSS_CODE, NULL, 0);
    session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, gss.data, gss.length),
             PGF_OK);
    CHECK_EQ(recorder.frames[0].category, PGF_CAT_GSS_REQUEST);
    uint8_t rejected = 'N';
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, &rejected, 1),
             PGF_OK);
    CHECK_EQ(recorder.frames[1].category, PGF_CAT_NEGOTIATION);
    CHECK_EQ(recorder.frames[1].type, 'N');
    pgf_session_free(session);
    buffer_free(&gss);
}

static void test_extended_protocol(void) {
    printf("TEST extended protocol\n");
    Buffer client;
    buffer_init(&client, 512);
    Buffer parse_payload;
    buffer_init(&parse_payload, 128);
    buffer_cstring(&parse_payload, "stmt_select");
    buffer_cstring(&parse_payload, "SELECT $1");
    buffer_u16(&parse_payload, 0);
    buffer_frame(&client, 'P', parse_payload.data, parse_payload.length);

    Buffer bind_payload;
    buffer_init(&bind_payload, 128);
    buffer_cstring(&bind_payload, "portal_1");
    buffer_cstring(&bind_payload, "stmt_select");
    buffer_u16(&bind_payload, 0);
    buffer_u16(&bind_payload, 0);
    buffer_u16(&bind_payload, 0);
    buffer_frame(&client, 'B', bind_payload.data, bind_payload.length);

    Buffer describe_payload;
    buffer_init(&describe_payload, 64);
    buffer_u8(&describe_payload, 'S');
    buffer_cstring(&describe_payload, "stmt_select");
    buffer_frame(&client, 'D', describe_payload.data,
                 describe_payload.length);

    Buffer execute_payload;
    buffer_init(&execute_payload, 64);
    buffer_cstring(&execute_payload, "portal_1");
    buffer_u32(&execute_payload, 0);
    buffer_frame(&client, 'E', execute_payload.data,
                 execute_payload.length);

    buffer_frame(&client, 'H', NULL, 0);
    buffer_frame(&client, 'S', NULL, 0);

    Buffer close_payload;
    buffer_init(&close_payload, 64);
    buffer_u8(&close_payload, 'P');
    buffer_cstring(&close_payload, "stmt_select");
    buffer_frame(&client, 'C', close_payload.data, close_payload.length);
    buffer_frame(&client, 'X', NULL, 0);

    pgf_session *session = test_typed_session();
    CHECK_EQ(feed_mode(session, PGF_DIR_CLIENT, client.data, client.length,
                       CHUNK_RANDOM, 7),
             PGF_OK);
    const pgf_category expected_client[] = {
        PGF_CAT_PARSE, PGF_CAT_BIND, PGF_CAT_DESCRIBE, PGF_CAT_EXECUTE,
        PGF_CAT_FLUSH, PGF_CAT_SYNC, PGF_CAT_CLOSE, PGF_CAT_TERMINATE};
    expect_categories(&recorder, expected_client, 8);
    const pgf_state *state = pgf_session_state(session);
    CHECK_STR(state->last_statement, "stmt_select");
    CHECK_STR(state->last_portal, "portal_1");
    CHECK_EQ(state->last_object_kind, 'P');
    CHECK_STR(state->last_object, "stmt_select");
    CHECK_EQ(state->phase, PGF_PHASE_CLOSED);
    pgf_session_free(session);

    Buffer server;
    buffer_init(&server, 512);
    buffer_frame(&server, '1', NULL, 0);

    Buffer parameter_description;
    buffer_init(&parameter_description, 64);
    buffer_u16(&parameter_description, 1);
    buffer_u32(&parameter_description, 23);
    buffer_frame(&server, 't', parameter_description.data,
                 parameter_description.length);

    Buffer row_description;
    buffer_init(&row_description, 128);
    buffer_u16(&row_description, 1);
    buffer_cstring(&row_description, "id");
    buffer_u32(&row_description, 0);
    buffer_u16(&row_description, 0);
    buffer_u32(&row_description, 23);
    buffer_i32(&row_description, 4);
    buffer_i32(&row_description, -1);
    buffer_u16(&row_description, 0);
    buffer_frame(&server, 'T', row_description.data, row_description.length);

    Buffer data_row;
    buffer_init(&data_row, 64);
    buffer_u16(&data_row, 1);
    buffer_i32(&data_row, 2);
    buffer_put(&data_row, "42", 2);
    buffer_frame(&server, 'D', data_row.data, data_row.length);

    buffer_frame(&server, '2', NULL, 0);
    Buffer command_complete;
    buffer_init(&command_complete, 64);
    buffer_cstring(&command_complete, "SELECT 1");
    buffer_frame(&server, 'C', command_complete.data,
                 command_complete.length);
    buffer_u8(&server, 'Z');
    buffer_u32(&server, 5);
    buffer_u8(&server, 'T');

    session = test_session();
    CHECK_EQ(feed_mode(session, PGF_DIR_SERVER, server.data, server.length,
                       CHUNK_FIXED_7, 0),
             PGF_OK);
    const pgf_category expected_server[] = {
        PGF_CAT_PARSE_COMPLETE, PGF_CAT_PARAMETER_DESCRIPTION,
        PGF_CAT_ROW_DESCRIPTION, PGF_CAT_DATA_ROW, PGF_CAT_BIND_COMPLETE,
        PGF_CAT_COMMAND_COMPLETE, PGF_CAT_READY};
    expect_categories(&recorder, expected_server, 7);
    state = pgf_session_state(session);
    CHECK_STR(state->last_command, "SELECT 1");
    CHECK_EQ(state->ready, PGF_READY_IN_TRANSACTION);
    CHECK_EQ(state->phase, PGF_PHASE_READY);
    pgf_session_free(session);

    buffer_free(&client);
    buffer_free(&parse_payload);
    buffer_free(&bind_payload);
    buffer_free(&describe_payload);
    buffer_free(&execute_payload);
    buffer_free(&close_payload);
    buffer_free(&server);
    buffer_free(&parameter_description);
    buffer_free(&row_description);
    buffer_free(&data_row);
    buffer_free(&command_complete);
}

static void test_copy_in(void) {
    printf("TEST COPY IN\n");
    Buffer query;
    buffer_init(&query, 64);
    buffer_cstring_frame(&query, 'Q', "COPY t FROM STDIN");

    Buffer response;
    buffer_init(&response, 32);
    uint8_t copy_response[7] = {0, 0, 2, 0, 0, 0, 0};
    buffer_frame(&response, 'G', copy_response, sizeof(copy_response));

    Buffer data;
    buffer_init(&data, 4096);
    buffer_frame(&data, 'd', "COPY DATA 1\n", 12);
    uint8_t large[65537];
    for (size_t index = 0; index < sizeof(large); ++index) {
        large[index] = (uint8_t)(index ^ (index >> 3));
    }
    buffer_frame(&data, 'd', large, sizeof(large));
    buffer_frame(&data, 'c', NULL, 0);

    Buffer done;
    buffer_init(&done, 64);
    Buffer command;
    buffer_init(&command, 32);
    buffer_cstring(&command, "COPY 2");
    buffer_frame(&done, 'C', command.data, command.length);
    buffer_u8(&done, 'Z');
    buffer_u32(&done, 5);
    buffer_u8(&done, 'I');

    pgf_session *session = test_typed_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, query.data, query.length),
             PGF_OK);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, response.data,
                              response.length),
             PGF_OK);
    const pgf_state *state = pgf_session_state(session);
    CHECK_EQ(state->copy, PGF_COPY_IN);
    CHECK_EQ(state->copy_format, 0);
    CHECK_EQ(state->copy_columns, 2);

    CHECK_EQ(feed_with_chunk_size(session, PGF_DIR_CLIENT, data.data,
                                  data.length, 1000),
             PGF_OK);
    CHECK_EQ(pgf_session_state(session)->copy_completing, true);

    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, done.data, done.length),
             PGF_OK);
    state = pgf_session_state(session);
    CHECK_EQ(state->copy, PGF_COPY_NONE);
    CHECK(!state->copy_completing);
    CHECK_STR(state->last_command, "COPY 2");
    CHECK_EQ(state->ready, PGF_READY_IDLE);
    CHECK_EQ(recorder.frame_count, 7);
    const pgf_category expected[] = {PGF_CAT_QUERY,
                                     PGF_CAT_COPY_IN_RESPONSE,
                                     PGF_CAT_COPY_DATA,
                                     PGF_CAT_COPY_DATA,
                                     PGF_CAT_COPY_DONE,
                                     PGF_CAT_COMMAND_COMPLETE,
                                     PGF_CAT_READY};
    expect_categories(&recorder, expected, 7);
    uint64_t expected_payload = 0;
    for (size_t index = 0; index < recorder.frame_count; ++index) {
        expected_payload += recorder.frames[index].payload_length;
    }
    CHECK_EQ(recorder.payload_total, expected_payload);

    pgf_session_free(session);
    buffer_free(&query);
    buffer_free(&response);
    buffer_free(&data);
    buffer_free(&done);
    buffer_free(&command);
}

static void test_copy_out_and_replication(void) {
    printf("TEST COPY OUT and replication\n");
    Buffer query;
    buffer_init(&query, 64);
    buffer_cstring_frame(&query, 'Q', "COPY t TO STDOUT");

    Buffer response;
    buffer_init(&response, 32);
    uint8_t copy_response[4] = {0, 0, 1, 0};
    buffer_frame(&response, 'H', copy_response, sizeof(copy_response));

    Buffer server_data;
    buffer_init(&server_data, 256);
    buffer_frame(&server_data, 'd', "row1\nrow2\n", 10);
    buffer_frame(&server_data, 'c', NULL, 0);

    Buffer done;
    buffer_init(&done, 64);
    Buffer command;
    buffer_init(&command, 32);
    buffer_cstring(&command, "COPY 2");
    buffer_frame(&done, 'C', command.data, command.length);
    buffer_u8(&done, 'Z');
    buffer_u32(&done, 5);
    buffer_u8(&done, 'I');

    pgf_session *session = test_typed_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, query.data, query.length),
             PGF_OK);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, response.data,
                              response.length),
             PGF_OK);
    CHECK_EQ(pgf_session_state(session)->copy, PGF_COPY_OUT);
    CHECK_EQ(feed_mode(session, PGF_DIR_SERVER, server_data.data,
                       server_data.length, CHUNK_BYTE, 0),
             PGF_OK);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, done.data, done.length),
             PGF_OK);
    const pgf_state *state = pgf_session_state(session);
    CHECK_EQ(state->copy, PGF_COPY_NONE);
    CHECK_EQ(state->ready, PGF_READY_IDLE);
    pgf_session_free(session);

    Buffer startup;
    buffer_init(&startup, 128);
    buffer_startup(&startup, "repl", "repl_db", "true");
    Buffer replication_query;
    buffer_init(&replication_query, 128);
    buffer_cstring_frame(&replication_query, 'Q',
                         "START_REPLICATION SLOT slot1 LOGICAL pgoutput");
    Buffer both_response;
    buffer_init(&both_response, 32);
    uint8_t both_payload[4] = {0, 0, 1, 0};
    buffer_frame(&both_response, 'W', both_payload, sizeof(both_payload));

    Buffer replication_client_data;
    buffer_init(&replication_client_data, 128);
    uint8_t standby[32];
    memset(standby, 0xa5, sizeof(standby));
    standby[0] = 'h';
    buffer_frame(&replication_client_data, 'd', standby, sizeof(standby));
    buffer_frame(&replication_client_data, 'c', NULL, 0);

    Buffer replication_server_data;
    buffer_init(&replication_server_data, 128);
    uint8_t wal[64];
    memset(wal, 0x5a, sizeof(wal));
    wal[0] = 'w';
    wal[1] = 1;
    wal[2] = 2;
    wal[3] = 'W';
    wal[4] = 0;
    buffer_frame(&replication_server_data, 'd', wal, sizeof(wal));
    buffer_frame(&replication_server_data, 'c', NULL, 0);

    Buffer replication_done;
    buffer_init(&replication_done, 64);
    Buffer replication_command;
    buffer_init(&replication_command, 32);
    buffer_cstring(&replication_command, "REPLICATION");
    buffer_frame(&replication_done, 'C', replication_command.data,
                 replication_command.length);
    buffer_u8(&replication_done, 'Z');
    buffer_u32(&replication_done, 5);
    buffer_u8(&replication_done, 'I');

    session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, startup.data,
                              startup.length),
             PGF_OK);
    CHECK(pgf_session_state(session)->replication);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT,
                              replication_query.data,
                              replication_query.length),
             PGF_OK);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, both_response.data,
                              both_response.length),
             PGF_OK);
    state = pgf_session_state(session);
    CHECK_EQ(state->copy, PGF_COPY_BOTH);
    CHECK(state->replication);
    CHECK_EQ(feed_with_chunk_size(session, PGF_DIR_CLIENT,
                                  replication_client_data.data,
                                  replication_client_data.length, 13),
             PGF_OK);
    CHECK_EQ(feed_mode(session, PGF_DIR_SERVER,
                       replication_server_data.data,
                       replication_server_data.length, CHUNK_BYTE, 0),
             PGF_OK);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER,
                              replication_done.data,
                              replication_done.length),
             PGF_OK);
    const pgf_category expected_replication[] = {
        PGF_CAT_STARTUP, PGF_CAT_QUERY, PGF_CAT_COPY_BOTH_RESPONSE,
        PGF_CAT_COPY_DATA, PGF_CAT_COPY_DONE, PGF_CAT_COPY_DATA,
        PGF_CAT_COPY_DONE, PGF_CAT_COMMAND_COMPLETE, PGF_CAT_READY};
    expect_categories(&recorder, expected_replication, 9);
    state = pgf_session_state(session);
    CHECK_EQ(state->copy, PGF_COPY_NONE);
    CHECK(state->replication);
    CHECK_STR(state->last_command, "REPLICATION");
    pgf_session_free(session);

    Buffer query_only;
    buffer_init(&query_only, 64);
    buffer_cstring_frame(&query_only, 'Q', "  start_replication foo");
    session = test_typed_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, query_only.data,
                              query_only.length),
             PGF_OK);
    CHECK(pgf_session_state(session)->replication);
    pgf_session_free(session);
    buffer_free(&startup);
    buffer_free(&replication_query);
    buffer_free(&both_response);
    buffer_free(&replication_client_data);
    buffer_free(&replication_server_data);
    buffer_free(&replication_done);
    buffer_free(&replication_command);
    buffer_free(&query_only);
    buffer_free(&query);
    buffer_free(&response);
    buffer_free(&server_data);
    buffer_free(&done);
    buffer_free(&command);
}

static void test_error_fields_and_locations(void) {
    printf("TEST error fields and locations\n");
    Buffer server;
    buffer_init(&server, 512);
    uint8_t key[8] = {0, 0, 0x07, 0xd0, 0, 0, 0x01, 0x02};
    buffer_frame(&server, 'K', key, sizeof(key));

    Buffer error_payload;
    buffer_init(&error_payload, 256);
    buffer_u8(&error_payload, 'S');
    buffer_cstring(&error_payload, "ERROR");
    buffer_u8(&error_payload, 'C');
    buffer_cstring(&error_payload, "42P01");
    buffer_u8(&error_payload, 'M');
    buffer_cstring(&error_payload, "relation \"missing\" does not exist");
    buffer_u8(&error_payload, 'P');
    buffer_cstring(&error_payload, "12");
    buffer_u8(&error_payload, 'p');
    buffer_cstring(&error_payload, "18");
    buffer_u8(&error_payload, 'L');
    buffer_cstring(&error_payload, "42");
    buffer_u8(&error_payload, 'F');
    buffer_cstring(&error_payload, "parse_relation.c");
    buffer_u8(&error_payload, 'R');
    buffer_cstring(&error_payload, "parserOpenTable");
    buffer_u8(&error_payload, 0);
    buffer_frame(&server, 'E', error_payload.data, error_payload.length);

    pgf_session *session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, server.data,
                              server.length),
             PGF_OK);
    CHECK_EQ(recorder.frame_count, 2);
    CHECK_EQ(recorder.frames[1].category, PGF_CAT_ERROR);
    CHECK_EQ(recorder.frames[1].frame_offset, 13U);
    CHECK_EQ(recorder.frames[1].payload_offset, 18U);
    const pgf_protocol_error *error = &pgf_session_state(session)->error;
    CHECK(error->present);
    CHECK_STR(error->severity, "ERROR");
    CHECK_STR(error->sqlstate, "42P01");
    CHECK_STR(error->message, "relation \"missing\" does not exist");
    CHECK(error->has_position);
    CHECK_EQ(error->position, 12U);
    CHECK(error->has_internal_position);
    CHECK_EQ(error->internal_position, 18U);
    CHECK(error->has_line);
    CHECK_EQ(error->line, 42U);
    CHECK_STR(error->file, "parse_relation.c");
    CHECK_STR(error->routine, "parserOpenTable");

    pgf_session_free(session);
    session = test_session();
    CHECK_EQ(feed_mode(session, PGF_DIR_SERVER, server.data, server.length,
                       CHUNK_RANDOM, 123),
             PGF_OK);
    error = &pgf_session_state(session)->error;
    CHECK_STR(error->sqlstate, "42P01");
    CHECK_EQ(error->position, 12U);
    CHECK_EQ(recorder.frames[1].frame_offset, 13U);
    pgf_session_free(session);
    buffer_free(&server);
    buffer_free(&error_payload);

    Buffer bad_length;
    buffer_init(&bad_length, 64);
    buffer_frame(&bad_length, 'X', NULL, 0);
    size_t bad_start = bad_length.length;
    buffer_u8(&bad_length, 'Q');
    buffer_u32(&bad_length, 3);
    buffer_put(&bad_length, "abcdef", 6);

    session = test_typed_session();
    int status = pgf_session_feed(session, PGF_DIR_CLIENT, bad_length.data,
                                  bad_length.length);
    CHECK_EQ(status, PGF_INVALID_LENGTH);
    const pgf_parse_error *parse_error = pgf_session_error(session);
    CHECK(parse_error->valid);
    CHECK_EQ(parse_error->code, PGF_INVALID_LENGTH);
    CHECK_EQ(parse_error->direction, PGF_DIR_CLIENT);
    CHECK_EQ(parse_error->frame_start, 5U);
    CHECK_EQ(parse_error->offset, bad_start + 1U);
    CHECK_EQ(parse_error->frame_offset, 1U);
    CHECK_EQ(parse_error->expected, 4U);
    CHECK_EQ(parse_error->actual, 3U);
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, bad_length.data,
                              bad_length.length),
             PGF_INVALID_LENGTH);
    pgf_session_free(session);
    buffer_free(&bad_length);

    uint8_t truncated[] = {'Q', 0, 0, 0, 10, 's', 'e', 'l'};
    session = test_typed_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, truncated, 3),
             PGF_OK);
    CHECK(pgf_session_pending(session, PGF_DIR_CLIENT));
    CHECK_EQ(pgf_session_finish(session), PGF_TRUNCATED_STREAM);
    parse_error = pgf_session_error(session);
    CHECK_EQ(parse_error->code, PGF_TRUNCATED_STREAM);
    CHECK_EQ(parse_error->frame_start, 0U);
    CHECK_EQ(parse_error->offset, 3U);
    pgf_session_free(session);

    session = test_typed_session();
    CHECK_EQ(feed_mode(session, PGF_DIR_CLIENT, truncated, sizeof(truncated),
                       CHUNK_BYTE, 0),
             PGF_OK);
    CHECK_EQ(pgf_session_finish(session), PGF_TRUNCATED_STREAM);
    parse_error = pgf_session_error(session);
    CHECK_EQ(parse_error->offset, sizeof(truncated));
    CHECK_EQ(parse_error->frame_start, 0U);
    pgf_session_free(session);
}

static void test_chunk_equivalence_mixed(void) {
    printf("TEST chunk equivalence mixed streams\n");
    Buffer client;
    buffer_init(&client, 1024);
    buffer_startup(&client, "mixed_user", "mixed_db", NULL);
    buffer_cstring_frame(&client, 'Q', "SELECT 'mixed'");
    uint8_t unknown[10] = {9, 8, 7, 6, 5, 4, 3, 2, 1, 0};
    buffer_frame(&client, 0x7e, unknown, sizeof(unknown));
    buffer_frame(&client, 'd', unknown, sizeof(unknown));
    buffer_frame(&client, 'S', NULL, 0);

    Buffer server;
    buffer_init(&server, 1024);
    uint32_t auth_ok = 0;
    buffer_frame(&server, 'R', &auth_ok, sizeof(auth_ok));
    uint8_t key[8] = {0, 0, 0x12, 0x34, 0x56, 0x78, 0x9a, 0xbc};
    buffer_frame(&server, 'K', key, sizeof(key));
    Buffer error_payload;
    buffer_init(&error_payload, 128);
    buffer_u8(&error_payload, 'C');
    buffer_cstring(&error_payload, "22012");
    buffer_u8(&error_payload, 'P');
    buffer_cstring(&error_payload, "7");
    buffer_u8(&error_payload, 0);
    buffer_frame(&server, 'E', error_payload.data, error_payload.length);
    buffer_u8(&server, 'Z');
    buffer_u32(&server, 5);
    buffer_u8(&server, 'E');

    pgf_session *base_session = test_session();
    CHECK_EQ(pgf_session_feed(base_session, PGF_DIR_CLIENT, client.data,
                              client.length),
             PGF_OK);
    CHECK_EQ(pgf_session_feed(base_session, PGF_DIR_SERVER, server.data,
                              server.length),
             PGF_OK);
    Recorder base_recorder = recorder;
    const pgf_state *base_state = pgf_session_state(base_session);

    ChunkMode modes[] = {CHUNK_BYTE, CHUNK_FIXED_3, CHUNK_FIXED_7,
                        CHUNK_RANDOM};
    uint32_t seeds[] = {1, 2, 3, 99};
    for (size_t mode_index = 0; mode_index < 4; ++mode_index) {
        pgf_session *session = test_session();
        CHECK_EQ(feed_mode(session, PGF_DIR_CLIENT, client.data, client.length,
                           modes[mode_index], seeds[mode_index]),
                 PGF_OK);
        CHECK_EQ(feed_mode(session, PGF_DIR_SERVER, server.data,
                           server.length, modes[mode_index],
                           seeds[mode_index] + 100),
                 PGF_OK);
        compare_recorder_to_base(&base_recorder, &recorder);
        const pgf_state *state = pgf_session_state(session);
        CHECK_STR(state->startup.user, base_state->startup.user);
        CHECK_EQ(state->backend_key.pid, base_state->backend_key.pid);
        CHECK_EQ(state->backend_key.secret, base_state->backend_key.secret);
        CHECK_STR(state->error.sqlstate, base_state->error.sqlstate);
        CHECK_EQ(state->error.position, base_state->error.position);
        CHECK_EQ(state->ready, base_state->ready);
        pgf_session_free(session);
    }
    pgf_session_free(base_session);
    buffer_free(&client);
    buffer_free(&server);
    buffer_free(&error_payload);
}

static void test_server_special_types(void) {
    printf("TEST function call and protocol negotiation types\n");
    Buffer server;
    buffer_init(&server, 128);
    int32_t function_result_length = -1;
    buffer_frame(&server, 'V', &function_result_length,
                 sizeof(function_result_length));
    Buffer negotiation;
    buffer_init(&negotiation, 64);
    buffer_u32(&negotiation, 2);
    buffer_u32(&negotiation, 0);
    buffer_frame(&server, 'v', negotiation.data, negotiation.length);

    pgf_session *session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, server.data,
                              server.length),
             PGF_OK);
    const pgf_category expected[] = {PGF_CAT_FUNCTION_CALL_RESULT,
                                     PGF_CAT_NEGOTIATE_VERSION};
    expect_categories(&recorder, expected, 2);
    CHECK_EQ(recorder.frames[0].type, 'V');
    CHECK_EQ(recorder.frames[1].type, 'v');
    pgf_session_free(session);
    buffer_free(&server);
    buffer_free(&negotiation);
}

static void test_protocol_32_and_variable_keys(void) {
    printf("TEST protocol 3.2 and variable backend keys\n");
    Buffer startup;
    buffer_init(&startup, 128);
    size_t startup_start = startup.length;
    buffer_u32(&startup, 0);
    buffer_u32(&startup, 196610);
    buffer_cstring(&startup, "user");
    buffer_cstring(&startup, "v32_user");
    buffer_cstring(&startup, "database");
    buffer_cstring(&startup, "v32_db");
    buffer_patch_u32(&startup, startup_start,
                     (uint32_t)(startup.length - startup_start));

    pgf_session *session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, startup.data,
                              startup.length),
             PGF_OK);
    CHECK_EQ(recorder.frames[0].category, PGF_CAT_STARTUP);
    CHECK_EQ(pgf_session_state(session)->startup.protocol_version, 196610U);
    CHECK_STR(pgf_session_state(session)->startup.user, "v32_user");
    pgf_session_free(session);
    buffer_free(&startup);

    Buffer server;
    buffer_init(&server, 128);
    uint8_t key_payload[36];
    memset(key_payload, 0, sizeof(key_payload));
    key_payload[0] = 0x01;
    key_payload[1] = 0x02;
    key_payload[2] = 0x03;
    key_payload[3] = 0x04;
    for (size_t index = 4; index < sizeof(key_payload); ++index) {
        key_payload[index] = (uint8_t)(0x80 + index);
    }
    buffer_frame(&server, 'K', key_payload, sizeof(key_payload));

    session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, server.data,
                              server.length),
             PGF_OK);
    const pgf_backend_key *backend_key =
        &pgf_session_state(session)->backend_key;
    CHECK(backend_key->valid);
    CHECK_EQ(backend_key->pid, 0x01020304U);
    CHECK_EQ(backend_key->secret_length, 32U);
    CHECK_EQ(backend_key->secret,
             ((uint32_t)key_payload[4] << 24) |
                 ((uint32_t)key_payload[5] << 16) |
                 ((uint32_t)key_payload[6] << 8) | key_payload[7]);
    CHECK(memcmp(backend_key->secret_bytes, key_payload + 4, 32) == 0);
    CHECK(pgf_session_state_bytes() < 64U * 1024U);
    pgf_session_free(session);
    buffer_free(&server);

    Buffer cancel;
    buffer_init(&cancel, 128);
    uint8_t cancel_secret[40];
    memset(cancel_secret, 0x5a, sizeof(cancel_secret));
    uint8_t cancel_extra[44];
    memset(cancel_extra, 0, sizeof(cancel_extra));
    cancel_extra[0] = 0x0a;
    cancel_extra[1] = 0x0b;
    cancel_extra[2] = 0x0c;
    cancel_extra[3] = 0x0d;
    memcpy(cancel_extra + 4, cancel_secret, sizeof(cancel_secret));
    buffer_special(&cancel, PGF_TEST_CANCEL_CODE, cancel_extra,
                   sizeof(cancel_extra));

    session = test_session();
    CHECK_EQ(pgf_session_feed(session, PGF_DIR_CLIENT, cancel.data,
                              cancel.length),
             PGF_OK);
    const pgf_backend_key *cancel_key =
        &pgf_session_state(session)->cancel_key;
    CHECK_EQ(recorder.frames[0].category, PGF_CAT_CANCEL_REQUEST);
    CHECK(cancel_key->valid);
    CHECK_EQ(cancel_key->pid, 0x0a0b0c0dU);
    CHECK_EQ(cancel_key->secret_length, 40U);
    CHECK(memcmp(cancel_key->secret_bytes, cancel_secret,
                 sizeof(cancel_secret)) == 0);
    pgf_session_free(session);
    buffer_free(&cancel);
}

static void test_thousand_sessions_linear_isolation(void) {
    printf("TEST 1000 sessions isolation/memory\n");
    const size_t session_size = pgf_session_size();
    CHECK(session_size < 64U * 1024U);
    const size_t count = 1000;
    uint8_t *storage = calloc(count, session_size);
    CHECK(storage != NULL);

    for (size_t index = 0; index < count; ++index) {
        pgf_session *session = (pgf_session *)(storage + index * session_size);
        CHECK_EQ(pgf_session_init(session), PGF_OK);
        uint8_t stream[19];
        memset(stream, 0, sizeof(stream));
        stream[0] = 'K';
        stream[1] = 0;
        stream[2] = 0;
        stream[3] = 0;
        stream[4] = 12;
        uint32_t pid = (uint32_t)(1000 + index);
        uint32_t secret = (uint32_t)(0x10000000U + index);
        stream[5] = (uint8_t)(pid >> 24);
        stream[6] = (uint8_t)(pid >> 16);
        stream[7] = (uint8_t)(pid >> 8);
        stream[8] = (uint8_t)pid;
        stream[9] = (uint8_t)(secret >> 24);
        stream[10] = (uint8_t)(secret >> 16);
        stream[11] = (uint8_t)(secret >> 8);
        stream[12] = (uint8_t)secret;
        stream[13] = 'Z';
        stream[14] = 0;
        stream[15] = 0;
        stream[16] = 0;
        stream[17] = 5;
        stream[18] = 'I';
        CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, stream,
                                  sizeof(stream)),
                 PGF_OK);
        const pgf_state *state = pgf_session_state(session);
        CHECK(state->backend_key.valid);
        CHECK_EQ(state->backend_key.pid, pid);
        CHECK_EQ(state->backend_key.secret, secret);
        CHECK_EQ(state->ready, PGF_READY_IDLE);
    }
    free(storage);

    enum { INTERLEAVED = 32 };
    const size_t interleaved_bytes = 19;
    uint8_t *streams = calloc(INTERLEAVED, interleaved_bytes);
    uint8_t *interleaved_storage = calloc(INTERLEAVED, session_size);
    CHECK(streams != NULL);
    CHECK(interleaved_storage != NULL);

    for (int index = 0; index < INTERLEAVED; ++index) {
        uint32_t pid = (uint32_t)(7000 + index);
        uint32_t secret = (uint32_t)(0x20000000U + index);
        uint8_t *stream = streams + (size_t)index * interleaved_bytes;
        stream[0] = 'K';
        stream[1] = 0;
        stream[2] = 0;
        stream[3] = 0;
        stream[4] = 12;
        stream[5] = (uint8_t)(pid >> 24);
        stream[6] = (uint8_t)(pid >> 16);
        stream[7] = (uint8_t)(pid >> 8);
        stream[8] = (uint8_t)pid;
        stream[9] = (uint8_t)(secret >> 24);
        stream[10] = (uint8_t)(secret >> 16);
        stream[11] = (uint8_t)(secret >> 8);
        stream[12] = (uint8_t)secret;
        stream[13] = 'Z';
        stream[14] = 0;
        stream[15] = 0;
        stream[16] = 0;
        stream[17] = 5;
        stream[18] = 'I';
        pgf_session *session =
            (pgf_session *)(interleaved_storage + (size_t)index * session_size);
        CHECK_EQ(pgf_session_init(session), PGF_OK);
    }

    for (size_t position = 0; position < interleaved_bytes; ++position) {
        for (int index = 0; index < INTERLEAVED; ++index) {
            pgf_session *session =
                (pgf_session *)(interleaved_storage +
                                (size_t)index * session_size);
            uint8_t byte = streams[(size_t)index * interleaved_bytes +
                                   position];
            CHECK_EQ(pgf_session_feed(session, PGF_DIR_SERVER, &byte, 1),
                     PGF_OK);
        }
    }

    for (int index = 0; index < INTERLEAVED; ++index) {
        pgf_session *session =
            (pgf_session *)(interleaved_storage + (size_t)index * session_size);
        const pgf_state *state = pgf_session_state(session);
        uint32_t expected_pid = (uint32_t)(7000 + index);
        uint32_t expected_secret = (uint32_t)(0x20000000U + index);
        CHECK(state->backend_key.valid);
        CHECK_EQ(state->backend_key.pid, expected_pid);
        CHECK_EQ(state->backend_key.secret, expected_secret);
        CHECK_EQ(state->ready, PGF_READY_IDLE);
    }

    free(interleaved_storage);
    free(streams);
}

int main(void) {
    test_startup_backend_key_ready();
    test_every_cut_and_byte_chunks();
    test_unknown_types_keep_next_frame();
    test_oversized_body_bounded_state();
    test_negotiation_and_cancel();
    test_extended_protocol();
    test_copy_in();
    test_copy_out_and_replication();
    test_error_fields_and_locations();
    test_chunk_equivalence_mixed();
    test_server_special_types();
    test_protocol_32_and_variable_keys();
    test_thousand_sessions_linear_isolation();

    printf("\n%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
