#include "pgframe/pgframe.h"

#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PGF_PROTOCOL_VERSION_3_0 UINT32_C(0x00030000)
#define PGF_PROTOCOL_MAJOR_3_MASK UINT32_C(0xffff0000)
#define PGF_SSL_REQUEST_CODE UINT32_C(0x04d2162f)
#define PGF_CANCEL_REQUEST_CODE UINT32_C(0x04d2162e)
#define PGF_GSSENC_REQUEST_CODE UINT32_C(0x04d21630)

typedef enum pgf_tap_kind {
    TAP_NONE = 0,
    TAP_FIXED_U8,
    TAP_FIXED_U32,
    TAP_KEY8,
    TAP_VARIABLE_KEY,
    TAP_COPY_RESP,
    TAP_ERROR_FIELDS,
    TAP_PARAM_STATUS,
    TAP_STARTUP,
    TAP_CSTRING,
    TAP_LEADING_CSTRING,
    TAP_QUERY_HEAD
} pgf_tap_kind;

typedef struct pgf_tap {
    pgf_tap_kind kind;
    uint32_t need;
    uint32_t got;
    uint32_t fixed_value;
    uint8_t byte_value;
    uint32_t pid;
    uint32_t secret;
    uint8_t copy_format;
    uint16_t copy_columns;
    uint8_t scratch[16];
    uint8_t key_secret[PGF_BACKEND_SECRET_CAP];
    size_t key_secret_len;

    uint8_t stage;
    uint8_t field_type;
    char field[PGF_MESSAGE_CAP];
    size_t field_len;
    bool field_overflow;

    char name[PGF_NAME_CAP];
    size_t name_len;
    char value[PGF_MESSAGE_CAP];
    size_t value_len;

    uint8_t head[48];
    size_t head_len;
} pgf_tap;

typedef enum pgf_frame_mode {
    PGF_FM_HEADER = 0,
    PGF_FM_PAYLOAD = 1,
    PGF_FM_NEGOTIATION = 2
} pgf_frame_mode;

typedef struct pgf_framer {
    uint8_t header[8];
    uint8_t header_have;
    uint8_t header_need;
    bool expect_startup;
    pgf_frame_mode mode;

    uint64_t stream_offset;
    uint64_t frame_start;
    uint64_t frame_ordinal;

    uint32_t length;
    uint32_t payload_remaining;
    uint64_t payload_seen;

    pgf_frame_info info;
    pgf_tap tap;
} pgf_framer;

struct pgf_session {
    pgf_state state;
    pgf_framer framer[2];
    pgf_parse_error error;
    pgf_frame_callback on_frame;
    pgf_payload_callback on_payload;
    void *user;
    bool fatal;
};

static uint16_t pgf_be16(const uint8_t *bytes) {
    return (uint16_t)(((uint16_t)bytes[0] << 8) | bytes[1]);
}

static uint32_t pgf_be32(const uint8_t *bytes) {
    return ((uint32_t)bytes[0] << 24) |
           ((uint32_t)bytes[1] << 16) |
           ((uint32_t)bytes[2] << 8) |
           (uint32_t)bytes[3];
}

static void pgf_copy_bytes(char *destination, size_t capacity,
                            const char *source, size_t length) {
    if (capacity == 0) {
        return;
    }
    size_t copy_length = length < capacity - 1 ? length : capacity - 1;
    memcpy(destination, source, copy_length);
    destination[copy_length] = '\0';
}

static uint64_t pgf_parse_decimal(const char *text, size_t length) {
    uint64_t value = 0;
    for (size_t index = 0; index < length; ++index) {
        unsigned char digit = (unsigned char)text[index];
        if (digit < '0' || digit > '9') {
            break;
        }
        value = value * 10U + (uint64_t)(digit - '0');
    }
    return value;
}

static int pgf_fail(pgf_session *session, pgf_direction direction,
                    pgf_status code, uint64_t offset, uint64_t frame_start,
                    uint32_t frame_offset, uint32_t expected,
                    uint32_t actual, const char *format, ...) {
    va_list arguments;
    va_start(arguments, format);
    session->fatal = true;
    session->error = (pgf_parse_error){0};
    session->error.valid = true;
    session->error.code = code;
    session->error.direction = direction;
    session->error.offset = offset;
    session->error.frame_start = frame_start;
    session->error.frame_offset = frame_offset;
    session->error.expected = expected;
    session->error.actual = actual;
    vsnprintf(session->error.detail, sizeof(session->error.detail),
              format, arguments);
    va_end(arguments);
    return (int)code;
}

static pgf_category pgf_classify(pgf_direction direction, uint8_t type,
                                 pgf_frame_kind kind) {
    if (kind != PGF_FRAME_TYPED) {
        switch (kind) {
        case PGF_FRAME_STARTUP:
            return PGF_CAT_STARTUP;
        case PGF_FRAME_SSL_REQUEST:
            return PGF_CAT_SSL_REQUEST;
        case PGF_FRAME_GSS_REQUEST:
            return PGF_CAT_GSS_REQUEST;
        case PGF_FRAME_CANCEL_REQUEST:
            return PGF_CAT_CANCEL_REQUEST;
        case PGF_FRAME_NEGOTIATION:
            return PGF_CAT_NEGOTIATION;
        case PGF_FRAME_TYPED:
            break;
        }
    }

    if (direction == PGF_DIR_CLIENT) {
        switch (type) {
        case 'Q': return PGF_CAT_QUERY;
        case 'P': return PGF_CAT_PARSE;
        case 'B': return PGF_CAT_BIND;
        case 'D': return PGF_CAT_DESCRIBE;
        case 'E': return PGF_CAT_EXECUTE;
        case 'C': return PGF_CAT_CLOSE;
        case 'H': return PGF_CAT_FLUSH;
        case 'S': return PGF_CAT_SYNC;
        case 'X': return PGF_CAT_TERMINATE;
        case 'F': return PGF_CAT_FUNCTION_CALL;
        case 'd': return PGF_CAT_COPY_DATA;
        case 'c': return PGF_CAT_COPY_DONE;
        case 'f': return PGF_CAT_COPY_FAIL;
        default: return PGF_CAT_UNKNOWN;
        }
    }

    switch (type) {
    case 'R': return PGF_CAT_AUTH;
    case 'S': return PGF_CAT_PARAMETER_STATUS;
    case 'K': return PGF_CAT_BACKEND_KEY;
    case 'Z': return PGF_CAT_READY;
    case 'E': return PGF_CAT_ERROR;
    case 'N': return PGF_CAT_NOTICE;
    case 'v': return PGF_CAT_NEGOTIATE_VERSION;
    case 'G': return PGF_CAT_COPY_IN_RESPONSE;
    case 'H': return PGF_CAT_COPY_OUT_RESPONSE;
    case 'W': return PGF_CAT_COPY_BOTH_RESPONSE;
    case 'd': return PGF_CAT_COPY_DATA;
    case 'c': return PGF_CAT_COPY_DONE;
    case 'f': return PGF_CAT_COPY_FAIL;
    case 'T': return PGF_CAT_ROW_DESCRIPTION;
    case 'D': return PGF_CAT_DATA_ROW;
    case 'C': return PGF_CAT_COMMAND_COMPLETE;
    case '1': return PGF_CAT_PARSE_COMPLETE;
    case '2': return PGF_CAT_BIND_COMPLETE;
    case '3': return PGF_CAT_CLOSE_COMPLETE;
    case 'I': return PGF_CAT_EMPTY_QUERY;
    case 'n': return PGF_CAT_NO_DATA;
    case 't': return PGF_CAT_PARAMETER_DESCRIPTION;
    case 's': return PGF_CAT_PORTAL_SUSPENDED;
    case 'A': return PGF_CAT_NOTIFICATION;
    case 'V': return PGF_CAT_FUNCTION_CALL_RESULT;
    default: return PGF_CAT_UNKNOWN;
    }
}

static void pgf_append_byte(char *buffer, size_t capacity, size_t *length,
                            bool *overflow, uint8_t byte) {
    if (*length + 1 < capacity) {
        buffer[*length] = (char)byte;
        ++*length;
    } else {
        *overflow = true;
    }
}

static void pgf_apply_error_field(pgf_protocol_error *error, uint8_t field_type,
                                 const char *value, size_t length) {
    switch (field_type) {
    case 'S':
        pgf_copy_bytes(error->severity, sizeof(error->severity), value, length);
        break;
    case 'C':
        pgf_copy_bytes(error->sqlstate, sizeof(error->sqlstate), value, length);
        break;
    case 'M':
        pgf_copy_bytes(error->message, sizeof(error->message), value, length);
        break;
    case 'P':
        error->has_position = true;
        error->position = pgf_parse_decimal(value, length);
        break;
    case 'p':
        error->has_internal_position = true;
        error->internal_position = pgf_parse_decimal(value, length);
        break;
    case 'L':
        error->has_line = true;
        error->line = (uint32_t)pgf_parse_decimal(value, length);
        break;
    case 'F':
        pgf_copy_bytes(error->file, sizeof(error->file), value, length);
        break;
    case 'R':
        pgf_copy_bytes(error->routine, sizeof(error->routine), value, length);
        break;
    default:
        break;
    }
}

static void pgf_tap_error_byte(pgf_tap *tap, pgf_state *state, uint8_t byte) {
    pgf_protocol_error *error = &state->error;
    if (tap->stage == 0) {
        if (byte == 0) {
            tap->stage = 99;
            return;
        }
        tap->field_type = byte;
        tap->field_len = 0;
        tap->field_overflow = false;
        tap->field[0] = '\0';
        tap->stage = 1;
        return;
    }
    if (tap->stage != 1) {
        return;
    }
    if (byte == 0) {
        tap->field[tap->field_len] = '\0';
        pgf_apply_error_field(error, tap->field_type, tap->field,
                              tap->field_len);
        tap->stage = 0;
    } else {
        pgf_append_byte(tap->field, sizeof(tap->field), &tap->field_len,
                        &tap->field_overflow, byte);
    }
}

static void pgf_apply_startup_pair(pgf_state *state, const char *key,
                                  const char *value) {
    if (strcmp(key, "user") == 0) {
        pgf_copy_bytes(state->startup.user, sizeof(state->startup.user),
                        value, strlen(value));
    } else if (strcmp(key, "database") == 0) {
        pgf_copy_bytes(state->startup.database,
                        sizeof(state->startup.database), value, strlen(value));
    } else if (strcmp(key, "replication") == 0) {
        pgf_copy_bytes(state->startup.replication,
                        sizeof(state->startup.replication), value,
                        strlen(value));
        state->replication = (strcmp(value, "true") == 0 ||
                              strcmp(value, "database") == 0);
    }
}

static void pgf_apply_parameter(pgf_state *state, const char *name,
                                const char *value) {
    if (strcmp(name, "server_version") == 0) {
        pgf_copy_bytes(state->server_version, sizeof(state->server_version),
                        value, strlen(value));
    } else if (strcmp(name, "client_encoding") == 0) {
        pgf_copy_bytes(state->client_encoding,
                        sizeof(state->client_encoding), value, strlen(value));
    }
}

static void pgf_tap_key_value_byte(pgf_tap *tap, pgf_state *state,
                                   uint8_t byte, bool startup) {
    if (tap->stage == 0) {
        if (byte == 0) {
            if (tap->name_len == 0) {
                tap->stage = 99;
                return;
            }
            tap->name[tap->name_len] = '\0';
            tap->value_len = 0;
            tap->value[0] = '\0';
            tap->stage = 1;
        } else {
            bool overflow = false;
            pgf_append_byte(tap->name, sizeof(tap->name), &tap->name_len,
                            &overflow, byte);
        }
        return;
    }
    if (tap->stage != 1) {
        return;
    }
    if (byte == 0) {
        tap->value[tap->value_len] = '\0';
        if (startup) {
            pgf_apply_startup_pair(state, tap->name, tap->value);
        } else {
            pgf_apply_parameter(state, tap->name, tap->value);
        }
        tap->name_len = 0;
        tap->name[0] = '\0';
        tap->value_len = 0;
        tap->value[0] = '\0';
        tap->stage = 0;
    } else {
        bool overflow = false;
        pgf_append_byte(tap->value, sizeof(tap->value), &tap->value_len,
                        &overflow, byte);
    }
}

static bool pgf_query_looks_like_replication(const uint8_t *bytes,
                                             size_t length) {
    size_t index = 0;
    while (index < length) {
        uint8_t byte = bytes[index];
        if (byte != ' ' && byte != '\t' && byte != '\n' && byte != '\r' &&
            byte != '\v' && byte != '\f') {
            break;
        }
        ++index;
    }

    static const char keyword[] = "START_REPLICATION";
    const size_t keyword_length = sizeof(keyword) - 1;
    if (length - index < keyword_length) {
        return false;
    }
    for (size_t offset = 0; offset < keyword_length; ++offset) {
        uint8_t actual = bytes[index + offset];
        if (actual >= 'a' && actual <= 'z') {
            actual = (uint8_t)(actual - 'a' + 'A');
        }
        if (actual != (uint8_t)keyword[offset]) {
            return false;
        }
    }
    size_t after = index + keyword_length;
    if (after < length) {
        uint8_t next = bytes[after];
        if (next != 0 && next != ' ' && next != '\t' && next != '\n' &&
            next != '\r' && next != '\v' && next != '\f') {
            return false;
        }
    }
    return true;
}

static void pgf_begin_tap(pgf_session *session, pgf_framer *framer) {
    pgf_tap *tap = &framer->tap;
    memset(tap, 0, sizeof(*tap));

    switch (framer->info.category) {
    case PGF_CAT_BACKEND_KEY:
    case PGF_CAT_CANCEL_REQUEST:
        tap->kind = TAP_VARIABLE_KEY;
        break;
    case PGF_CAT_READY:
        tap->kind = TAP_FIXED_U8;
        tap->need = 1;
        break;
    case PGF_CAT_AUTH:
        tap->kind = TAP_FIXED_U32;
        tap->need = 4;
        break;
    case PGF_CAT_COPY_IN_RESPONSE:
    case PGF_CAT_COPY_OUT_RESPONSE:
    case PGF_CAT_COPY_BOTH_RESPONSE:
        tap->kind = TAP_COPY_RESP;
        tap->need = 3;
        break;
    case PGF_CAT_ERROR:
        tap->kind = TAP_ERROR_FIELDS;
        memset(&session->state.error, 0, sizeof(session->state.error));
        session->state.error.present = true;
        break;
    case PGF_CAT_PARAMETER_STATUS:
        tap->kind = TAP_PARAM_STATUS;
        break;
    case PGF_CAT_STARTUP:
        tap->kind = TAP_STARTUP;
        break;
    case PGF_CAT_QUERY:
        tap->kind = TAP_QUERY_HEAD;
        break;
    case PGF_CAT_PARSE:
    case PGF_CAT_BIND:
    case PGF_CAT_EXECUTE:
    case PGF_CAT_COMMAND_COMPLETE:
        tap->kind = TAP_CSTRING;
        break;
    case PGF_CAT_DESCRIBE:
    case PGF_CAT_CLOSE:
        tap->kind = TAP_LEADING_CSTRING;
        break;
    default:
        tap->kind = TAP_NONE;
        break;
    }
}

static void pgf_tap_feed(pgf_session *session, pgf_framer *framer,
                         const uint8_t *data, size_t length) {
    pgf_tap *tap = &framer->tap;
    switch (tap->kind) {
    case TAP_NONE:
        return;
    case TAP_FIXED_U8:
    case TAP_FIXED_U32:
    case TAP_KEY8:
    case TAP_COPY_RESP: {
        uint32_t remaining = tap->need - tap->got;
        size_t take = length < remaining ? length : remaining;
        memcpy(tap->scratch + tap->got, data, take);
        tap->got += (uint32_t)take;
        if (tap->got == tap->need) {
            if (tap->kind == TAP_FIXED_U8) {
                tap->byte_value = tap->scratch[0];
            } else if (tap->kind == TAP_FIXED_U32) {
                tap->fixed_value = pgf_be32(tap->scratch);
            } else if (tap->kind == TAP_KEY8) {
                tap->pid = pgf_be32(tap->scratch);
                tap->secret = pgf_be32(tap->scratch + 4);
            } else {
                tap->copy_format = tap->scratch[0];
                tap->copy_columns = pgf_be16(tap->scratch + 1);
            }
        }
        return;
    }
    case TAP_VARIABLE_KEY: {
        uint32_t pid_needed = 4U - tap->got;
        size_t pid_take = length < pid_needed ? length : pid_needed;
        memcpy(tap->scratch + tap->got, data, pid_take);
        tap->got += (uint32_t)pid_take;

        const uint8_t *secret_data = data + pid_take;
        size_t secret_length = length - pid_take;
        size_t available = sizeof(tap->key_secret) - tap->key_secret_len;
        size_t copy_length = secret_length < available ? secret_length
                                                        : available;
        memcpy(tap->key_secret + tap->key_secret_len, secret_data,
               copy_length);
        tap->key_secret_len += copy_length;
        return;
    }
    case TAP_ERROR_FIELDS:
        for (size_t index = 0; index < length; ++index) {
            pgf_tap_error_byte(tap, &session->state, data[index]);
        }
        return;
    case TAP_STARTUP:
        for (size_t index = 0; index < length; ++index) {
            pgf_tap_key_value_byte(tap, &session->state, data[index], true);
        }
        return;
    case TAP_PARAM_STATUS:
        for (size_t index = 0; index < length; ++index) {
            pgf_tap_key_value_byte(tap, &session->state, data[index], false);
        }
        return;
    case TAP_CSTRING:
        if (tap->stage == 99) {
            return;
        }
        for (size_t index = 0; index < length; ++index) {
            uint8_t byte = data[index];
            if (byte == 0) {
                tap->name[tap->name_len] = '\0';
                tap->stage = 99;
                return;
            }
            bool overflow = false;
            pgf_append_byte(tap->name, sizeof(tap->name), &tap->name_len,
                            &overflow, byte);
        }
        return;
    case TAP_LEADING_CSTRING:
        for (size_t index = 0; index < length; ++index) {
            uint8_t byte = data[index];
            if (tap->stage == 0) {
                tap->byte_value = byte;
                tap->stage = 1;
                continue;
            }
            if (tap->stage == 99) {
                return;
            }
            if (byte == 0) {
                tap->name[tap->name_len] = '\0';
                tap->stage = 99;
                return;
            }
            bool overflow = false;
            pgf_append_byte(tap->name, sizeof(tap->name), &tap->name_len,
                            &overflow, byte);
        }
        return;
    case TAP_QUERY_HEAD: {
        size_t available = sizeof(tap->head) - tap->head_len;
        size_t take = length < available ? length : available;
        memcpy(tap->head + tap->head_len, data, take);
        tap->head_len += take;
        return;
    }
    }
}

static void pgf_tap_finish(pgf_session *session, pgf_framer *framer) {
    pgf_tap *tap = &framer->tap;
    pgf_state *state = &session->state;

    switch (tap->kind) {
    case TAP_VARIABLE_KEY:
        if (tap->got == 4) {
            pgf_backend_key *key =
                framer->info.category == PGF_CAT_CANCEL_REQUEST
                    ? &state->cancel_key
                    : &state->backend_key;
            key->valid = true;
            key->pid = pgf_be32(tap->scratch);
            key->secret_length = tap->key_secret_len;
            if (key->secret_length != 0) {
                memcpy(key->secret_bytes, tap->key_secret,
                       key->secret_length);
            }
            if (key->secret_length >= 4) {
                key->secret = pgf_be32(key->secret_bytes);
            }
        }
        break;
    case TAP_KEY8:
        if (tap->got == 8) {
            pgf_backend_key *key =
                framer->info.category == PGF_CAT_CANCEL_REQUEST
                    ? &state->cancel_key
                    : &state->backend_key;
            key->valid = true;
            key->pid = tap->pid;
            key->secret = tap->secret;
        }
        break;
    case TAP_FIXED_U8:
        if (tap->got == 1 && framer->info.category == PGF_CAT_READY) {
            state->ready = (pgf_ready_state)tap->byte_value;
        }
        break;
    case TAP_FIXED_U32:
        if (tap->got == 4 && framer->info.category == PGF_CAT_AUTH) {
            state->auth_type = tap->fixed_value;
            state->auth_ok = (tap->fixed_value == 0);
        }
        break;
    case TAP_COPY_RESP:
        if (tap->got == 3) {
            state->copy_format = tap->copy_format;
            state->copy_columns = tap->copy_columns;
        }
        break;
    case TAP_CSTRING:
        if (tap->name_len < sizeof(tap->name)) {
            tap->name[tap->name_len] = '\0';
        }
        if (framer->info.category == PGF_CAT_PARSE) {
            pgf_copy_bytes(state->last_statement, sizeof(state->last_statement),
                           tap->name, strlen(tap->name));
        } else if (framer->info.category == PGF_CAT_BIND ||
                   framer->info.category == PGF_CAT_EXECUTE) {
            pgf_copy_bytes(state->last_portal, sizeof(state->last_portal),
                           tap->name, strlen(tap->name));
        } else if (framer->info.category == PGF_CAT_COMMAND_COMPLETE) {
            pgf_copy_bytes(state->last_command, sizeof(state->last_command),
                           tap->name, strlen(tap->name));
        }
        break;
    case TAP_LEADING_CSTRING:
        state->last_object_kind = tap->byte_value;
        pgf_copy_bytes(state->last_object, sizeof(state->last_object),
                       tap->name, strlen(tap->name));
        break;
    case TAP_QUERY_HEAD:
        if (pgf_query_looks_like_replication(tap->head, tap->head_len)) {
            state->replication = true;
        }
        break;
    default:
        break;
    }
    tap->kind = TAP_NONE;
}

static void pgf_apply_frame_state(pgf_session *session, pgf_framer *framer) {
    pgf_state *state = &session->state;
    switch (framer->info.category) {
    case PGF_CAT_STARTUP:
        state->phase = PGF_PHASE_AUTHENTICATING;
        break;
    case PGF_CAT_SSL_REQUEST:
    case PGF_CAT_GSS_REQUEST:
        state->phase = PGF_PHASE_NEGOTIATING;
        break;
    case PGF_CAT_CANCEL_REQUEST:
        state->phase = PGF_PHASE_CANCELLED;
        break;
    case PGF_CAT_READY:
        state->phase = PGF_PHASE_READY;
        state->copy = PGF_COPY_NONE;
        state->copy_completing = false;
        state->copy_failed = false;
        break;
    case PGF_CAT_COPY_IN_RESPONSE:
        state->copy = PGF_COPY_IN;
        state->copy_completing = false;
        state->copy_failed = false;
        break;
    case PGF_CAT_COPY_OUT_RESPONSE:
        state->copy = PGF_COPY_OUT;
        state->copy_completing = false;
        state->copy_failed = false;
        break;
    case PGF_CAT_COPY_BOTH_RESPONSE:
        state->copy = PGF_COPY_BOTH;
        state->replication = true;
        state->copy_completing = false;
        state->copy_failed = false;
        break;
    case PGF_CAT_COPY_DONE:
        state->copy_completing = true;
        break;
    case PGF_CAT_COPY_FAIL:
        state->copy_failed = true;
        break;
    case PGF_CAT_COMMAND_COMPLETE:
        if (state->copy != PGF_COPY_NONE) {
            state->copy = PGF_COPY_NONE;
            state->copy_completing = false;
        }
        break;
    case PGF_CAT_TERMINATE:
        state->phase = PGF_PHASE_CLOSED;
        break;
    default:
        break;
    }
}

static void pgf_reset_framer(pgf_framer *framer) {
    bool expect_startup = framer->expect_startup;
    uint64_t frame_ordinal = framer->frame_ordinal;
    uint64_t stream_offset = framer->stream_offset;
    memset(framer, 0, sizeof(*framer));
    framer->expect_startup = expect_startup;
    framer->frame_ordinal = frame_ordinal;
    framer->stream_offset = stream_offset;
    framer->header_need = expect_startup ? 8 : 5;
    framer->mode = PGF_FM_HEADER;
}

static int pgf_parse_header(pgf_session *session, pgf_framer *framer,
                            pgf_direction direction) {
    if (framer->header_need == 8) {
        uint32_t length = pgf_be32(framer->header);
        uint32_t code = pgf_be32(framer->header + 4);
        if (length < 8) {
            return pgf_fail(session, direction, PGF_INVALID_LENGTH,
                            framer->frame_start, framer->frame_start, 0, 8,
                            length, "startup length %u is smaller than 8",
                            length);
        }

        pgf_frame_kind kind;
        pgf_category category;
        if ((code & PGF_PROTOCOL_MAJOR_3_MASK) ==
            PGF_PROTOCOL_VERSION_3_0) {
            kind = PGF_FRAME_STARTUP;
            category = PGF_CAT_STARTUP;
            session->state.startup.seen = true;
            session->state.startup.protocol_version = code;
        } else if (code == PGF_SSL_REQUEST_CODE) {
            kind = PGF_FRAME_SSL_REQUEST;
            category = PGF_CAT_SSL_REQUEST;
            pgf_framer *server = &session->framer[PGF_DIR_SERVER];
            server->mode = PGF_FM_NEGOTIATION;
            server->frame_start = server->stream_offset;
        } else if (code == PGF_GSSENC_REQUEST_CODE) {
            kind = PGF_FRAME_GSS_REQUEST;
            category = PGF_CAT_GSS_REQUEST;
            pgf_framer *server = &session->framer[PGF_DIR_SERVER];
            server->mode = PGF_FM_NEGOTIATION;
            server->frame_start = server->stream_offset;
        } else if (code == PGF_CANCEL_REQUEST_CODE) {
            kind = PGF_FRAME_CANCEL_REQUEST;
            category = PGF_CAT_CANCEL_REQUEST;
        } else {
            return pgf_fail(session, direction, PGF_BAD_STARTUP_CODE,
                            framer->frame_start + 4, framer->frame_start, 4,
                            PGF_PROTOCOL_VERSION_3_0, code,
                            "unknown startup/request code 0x%08x", code);
        }

        framer->info = (pgf_frame_info){
            .direction = direction,
            .kind = kind,
            .category = category,
            .type = 0,
            .length = length,
            .payload_length = length - 8,
            .ordinal = ++framer->frame_ordinal,
            .frame_offset = framer->frame_start,
            .payload_offset = framer->stream_offset};
        framer->length = length;
        framer->payload_remaining = length - 8;
        framer->mode = PGF_FM_PAYLOAD;
        pgf_begin_tap(session, framer);
        return PGF_OK;
    }

    uint8_t type = framer->header[0];
    uint32_t length = pgf_be32(framer->header + 1);
    if (length < 4) {
        return pgf_fail(session, direction, PGF_INVALID_LENGTH,
                        framer->frame_start + 1, framer->frame_start, 1, 4,
                        length, "message length %u is smaller than 4",
                        length);
    }

    pgf_frame_kind kind = PGF_FRAME_TYPED;
    pgf_category category = pgf_classify(direction, type, kind);
    framer->info = (pgf_frame_info){
        .direction = direction,
        .kind = kind,
        .category = category,
        .type = type,
        .length = length,
        .payload_length = length - 4,
        .ordinal = ++framer->frame_ordinal,
        .frame_offset = framer->frame_start,
        .payload_offset = framer->stream_offset};
    framer->length = length;
    framer->payload_remaining = length - 4;
    framer->mode = PGF_FM_PAYLOAD;
    pgf_begin_tap(session, framer);
    return PGF_OK;
}

static void pgf_count_frame(pgf_session *session, const pgf_frame_info *info) {
    pgf_counters *counters = info->direction == PGF_DIR_CLIENT
                                 ? &session->state.client
                                 : &session->state.server;
    counters->frames += 1;
    counters->payload_bytes += info->payload_length;
    counters->bytes = 0;
    if (info->category == PGF_CAT_UNKNOWN) {
        counters->unknown_frames += 1;
    }
    if (info->category < PGF_CATEGORY_COUNT) {
        counters->categories[info->category] += 1;
    }
}

static void pgf_complete_frame(pgf_session *session, pgf_framer *framer,
                                pgf_direction direction) {
    pgf_tap_finish(session, framer);
    pgf_apply_frame_state(session, framer);
    pgf_count_frame(session, &framer->info);

    pgf_counters *counters = direction == PGF_DIR_CLIENT
                                ? &session->state.client
                                : &session->state.server;
    counters->bytes = framer->stream_offset;

    if (session->on_frame != NULL) {
        session->on_frame(session, &framer->info, session->user);
    }
    if (framer->info.kind == PGF_FRAME_STARTUP) {
        framer->expect_startup = false;
    }
    pgf_reset_framer(framer);
}

static void pgf_complete_negotiation(pgf_session *session,
                                     pgf_framer *framer, uint8_t byte) {
    framer->info = (pgf_frame_info){
        .direction = PGF_DIR_SERVER,
        .kind = PGF_FRAME_NEGOTIATION,
        .category = PGF_CAT_NEGOTIATION,
        .type = byte,
        .length = 1,
        .payload_length = 0,
        .ordinal = ++framer->frame_ordinal,
        .frame_offset = framer->frame_start,
        .payload_offset = framer->stream_offset};
    session->state.negotiation_byte = byte;
    session->state.phase = PGF_PHASE_INITIAL;
    pgf_count_frame(session, &framer->info);
    session->state.server.bytes = framer->stream_offset;
    if (session->on_frame != NULL) {
        session->on_frame(session, &framer->info, session->user);
    }
    pgf_reset_framer(framer);
}

size_t pgf_session_size(void) {
    return sizeof(pgf_session);
}

size_t pgf_session_state_bytes(void) {
    return sizeof(pgf_session);
}

int pgf_session_init(pgf_session *session) {
    if (session == NULL) {
        return PGF_INVALID_ARGUMENT;
    }
    memset(session, 0, sizeof(*session));
    session->framer[PGF_DIR_CLIENT].expect_startup = true;
    session->framer[PGF_DIR_CLIENT].header_need = 8;
    session->framer[PGF_DIR_SERVER].header_need = 5;
    return PGF_OK;
}

pgf_session *pgf_session_new(void) {
    pgf_session *session = calloc(1, sizeof(*session));
    if (session == NULL) {
        return NULL;
    }
    if (pgf_session_init(session) != PGF_OK) {
        free(session);
        return NULL;
    }
    return session;
}

void pgf_session_set_client_startup_mode(pgf_session *session,
                                         bool startup_style) {
    if (session == NULL) {
        return;
    }
    pgf_framer *framer = &session->framer[PGF_DIR_CLIENT];
    framer->expect_startup = startup_style;
    framer->header_need = startup_style ? 8 : 5;
    if (framer->mode == PGF_FM_HEADER) {
        framer->header_have = 0;
    }
}

void pgf_session_free(pgf_session *session) {
    free(session);
}

void pgf_session_set_callbacks(pgf_session *session,
                               pgf_frame_callback on_frame,
                               pgf_payload_callback on_payload,
                               void *user) {
    if (session == NULL) {
        return;
    }
    session->on_frame = on_frame;
    session->on_payload = on_payload;
    session->user = user;
}

int pgf_session_feed(pgf_session *session, pgf_direction direction,
                     const void *data, size_t length) {
    if (session == NULL || direction > PGF_DIR_SERVER) {
        return PGF_INVALID_ARGUMENT;
    }
    if (length != 0 && data == NULL) {
        return PGF_INVALID_ARGUMENT;
    }
    if (session->fatal) {
        return session->error.code;
    }

    pgf_framer *framer = &session->framer[direction];
    const uint8_t *pointer = (const uint8_t *)data;
    size_t available = length;

    while (available != 0) {
        if (framer->mode == PGF_FM_NEGOTIATION) {
            uint8_t byte = *pointer++;
            --available;
            ++framer->stream_offset;
            pgf_complete_negotiation(session, framer, byte);
            continue;
        }

        if (framer->mode == PGF_FM_HEADER) {
            if (framer->header_have == 0) {
                framer->frame_start = framer->stream_offset;
            }
            size_t needed = (size_t)framer->header_need -
                            (size_t)framer->header_have;
            size_t take = available < needed ? available : needed;
            memcpy(framer->header + framer->header_have, pointer, take);
            framer->header_have = (uint8_t)(framer->header_have + take);
            pointer += take;
            available -= take;
            framer->stream_offset += take;

            if (framer->header_have < framer->header_need) {
                return PGF_OK;
            }
            int status = pgf_parse_header(session, framer, direction);
            if (status != PGF_OK) {
                return status;
            }
        }

        if (framer->mode == PGF_FM_PAYLOAD) {
            size_t take = available;
            if (take > framer->payload_remaining) {
                take = framer->payload_remaining;
            }
            if (take != 0) {
                pgf_tap_feed(session, framer, pointer, take);
                if (session->on_payload != NULL) {
                    session->on_payload(session, &framer->info, pointer, take,
                                        session->user);
                }
                pointer += take;
                available -= take;
                framer->stream_offset += take;
                framer->payload_seen += take;
                framer->payload_remaining -= (uint32_t)take;
            }
            if (framer->payload_remaining == 0) {
                pgf_complete_frame(session, framer, direction);
            } else {
                return PGF_OK;
            }
        }
    }
    return PGF_OK;
}

int pgf_session_finish(pgf_session *session) {
    if (session == NULL) {
        return PGF_INVALID_ARGUMENT;
    }
    if (session->fatal) {
        return session->error.code;
    }

    for (pgf_direction direction = PGF_DIR_CLIENT;
         direction <= PGF_DIR_SERVER; direction++) {
        pgf_framer *framer = &session->framer[direction];
        if (framer->mode == PGF_FM_NEGOTIATION) {
            return pgf_fail(session, direction, PGF_TRUNCATED_STREAM,
                            framer->frame_start, framer->frame_start, 0, 1,
                            0, "truncated negotiation response");
        }
        if (framer->mode == PGF_FM_HEADER && framer->header_have != 0) {
            return pgf_fail(session, direction, PGF_TRUNCATED_STREAM,
                            framer->stream_offset, framer->frame_start,
                            framer->header_have, framer->header_need,
                            framer->header_have,
                            "truncated %s header",
                            direction == PGF_DIR_CLIENT ? "client" : "server");
        }
        if (framer->mode == PGF_FM_PAYLOAD &&
            framer->payload_remaining != 0) {
            uint32_t frame_offset = framer->header_need +
                                    (uint32_t)framer->payload_seen;
            return pgf_fail(session, direction, PGF_TRUNCATED_STREAM,
                            framer->stream_offset, framer->frame_start,
                            frame_offset, framer->length,
                            (uint32_t)(framer->header_need +
                                       framer->payload_seen),
                            "truncated message payload");
        }
    }
    return PGF_OK;
}

bool pgf_session_pending(const pgf_session *session,
                         pgf_direction direction) {
    if (session == NULL || direction > PGF_DIR_SERVER) {
        return false;
    }
    const pgf_framer *framer = &session->framer[direction];
    if (framer->mode == PGF_FM_NEGOTIATION) {
        return true;
    }
    if (framer->mode == PGF_FM_HEADER) {
        return framer->header_have != 0;
    }
    return framer->payload_remaining != 0;
}

const pgf_state *pgf_session_state(const pgf_session *session) {
    return session == NULL ? NULL : &session->state;
}

const pgf_parse_error *pgf_session_error(const pgf_session *session) {
    return session == NULL ? NULL : &session->error;
}

const char *pgf_category_name(pgf_category category) {
    switch (category) {
    case PGF_CAT_UNKNOWN: return "unknown";
    case PGF_CAT_STARTUP: return "startup";
    case PGF_CAT_SSL_REQUEST: return "ssl_request";
    case PGF_CAT_GSS_REQUEST: return "gss_request";
    case PGF_CAT_CANCEL_REQUEST: return "cancel_request";
    case PGF_CAT_NEGOTIATION: return "negotiation_response";
    case PGF_CAT_AUTH: return "authentication";
    case PGF_CAT_PARAMETER_STATUS: return "parameter_status";
    case PGF_CAT_BACKEND_KEY: return "backend_key";
    case PGF_CAT_READY: return "ready_for_query";
    case PGF_CAT_ERROR: return "error_response";
    case PGF_CAT_NOTICE: return "notice_response";
    case PGF_CAT_NEGOTIATE_VERSION: return "negotiate_protocol_version";
    case PGF_CAT_QUERY: return "query";
    case PGF_CAT_PARSE: return "parse";
    case PGF_CAT_BIND: return "bind";
    case PGF_CAT_DESCRIBE: return "describe";
    case PGF_CAT_EXECUTE: return "execute";
    case PGF_CAT_CLOSE: return "close";
    case PGF_CAT_FLUSH: return "flush";
    case PGF_CAT_SYNC: return "sync";
    case PGF_CAT_TERMINATE: return "terminate";
    case PGF_CAT_FUNCTION_CALL: return "function_call";
    case PGF_CAT_COPY_IN_RESPONSE: return "copy_in_response";
    case PGF_CAT_COPY_OUT_RESPONSE: return "copy_out_response";
    case PGF_CAT_COPY_BOTH_RESPONSE: return "copy_both_response";
    case PGF_CAT_COPY_DATA: return "copy_data";
    case PGF_CAT_COPY_DONE: return "copy_done";
    case PGF_CAT_COPY_FAIL: return "copy_fail";
    case PGF_CAT_ROW_DESCRIPTION: return "row_description";
    case PGF_CAT_DATA_ROW: return "data_row";
    case PGF_CAT_COMMAND_COMPLETE: return "command_complete";
    case PGF_CAT_PARSE_COMPLETE: return "parse_complete";
    case PGF_CAT_BIND_COMPLETE: return "bind_complete";
    case PGF_CAT_CLOSE_COMPLETE: return "close_complete";
    case PGF_CAT_EMPTY_QUERY: return "empty_query_response";
    case PGF_CAT_NO_DATA: return "no_data";
    case PGF_CAT_PARAMETER_DESCRIPTION: return "parameter_description";
    case PGF_CAT_PORTAL_SUSPENDED: return "portal_suspended";
    case PGF_CAT_NOTIFICATION: return "notification";
    case PGF_CAT_FUNCTION_CALL_RESULT: return "function_call_result";
    }
    return "invalid";
}

const char *pgf_status_name(int status) {
    switch ((pgf_status)status) {
    case PGF_OK: return "ok";
    case PGF_INVALID_ARGUMENT: return "invalid_argument";
    case PGF_INVALID_LENGTH: return "invalid_length";
    case PGF_BAD_STARTUP_CODE: return "bad_startup_code";
    case PGF_BAD_NEGOTIATION_BYTE: return "bad_negotiation_byte";
    case PGF_TRUNCATED_STREAM: return "truncated_stream";
    }
    return "unknown_status";
}
