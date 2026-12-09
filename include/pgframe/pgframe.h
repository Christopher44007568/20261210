#ifndef PGF_PGFRAME_H
#define PGF_PGFRAME_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define PGF_USER_CAP 64
#define PGF_DATABASE_CAP 128
#define PGF_NAME_CAP 64
#define PGF_COMMAND_CAP 64
#define PGF_SQLSTATE_CAP 6
#define PGF_SEVERITY_CAP 24
#define PGF_MESSAGE_CAP 256
#define PGF_FILE_CAP 96
#define PGF_ROUTINE_CAP 96
#define PGF_CATEGORY_COUNT 64
#define PGF_BACKEND_SECRET_CAP 256

typedef struct pgf_session pgf_session;

typedef enum pgf_direction {
    PGF_DIR_CLIENT = 0,
    PGF_DIR_SERVER = 1
} pgf_direction;

typedef enum pgf_status {
    PGF_OK = 0,
    PGF_INVALID_ARGUMENT = 1,
    PGF_INVALID_LENGTH = 10,
    PGF_BAD_STARTUP_CODE = 11,
    PGF_BAD_NEGOTIATION_BYTE = 12,
    PGF_TRUNCATED_STREAM = 13
} pgf_status;

typedef enum pgf_frame_kind {
    PGF_FRAME_TYPED = 0,
    PGF_FRAME_STARTUP = 1,
    PGF_FRAME_SSL_REQUEST = 2,
    PGF_FRAME_GSS_REQUEST = 3,
    PGF_FRAME_CANCEL_REQUEST = 4,
    PGF_FRAME_NEGOTIATION = 5
} pgf_frame_kind;

typedef enum pgf_category {
    PGF_CAT_UNKNOWN = 0,
    PGF_CAT_STARTUP = 1,
    PGF_CAT_SSL_REQUEST = 2,
    PGF_CAT_GSS_REQUEST = 3,
    PGF_CAT_CANCEL_REQUEST = 4,
    PGF_CAT_NEGOTIATION = 5,

    PGF_CAT_AUTH = 10,
    PGF_CAT_PARAMETER_STATUS = 11,
    PGF_CAT_BACKEND_KEY = 12,
    PGF_CAT_READY = 13,
    PGF_CAT_ERROR = 14,
    PGF_CAT_NOTICE = 15,
    PGF_CAT_NEGOTIATE_VERSION = 16,

    PGF_CAT_QUERY = 20,
    PGF_CAT_PARSE = 21,
    PGF_CAT_BIND = 22,
    PGF_CAT_DESCRIBE = 23,
    PGF_CAT_EXECUTE = 24,
    PGF_CAT_CLOSE = 25,
    PGF_CAT_FLUSH = 26,
    PGF_CAT_SYNC = 27,
    PGF_CAT_TERMINATE = 28,
    PGF_CAT_FUNCTION_CALL = 29,

    PGF_CAT_COPY_IN_RESPONSE = 30,
    PGF_CAT_COPY_OUT_RESPONSE = 31,
    PGF_CAT_COPY_BOTH_RESPONSE = 32,
    PGF_CAT_COPY_DATA = 33,
    PGF_CAT_COPY_DONE = 34,
    PGF_CAT_COPY_FAIL = 35,

    PGF_CAT_ROW_DESCRIPTION = 40,
    PGF_CAT_DATA_ROW = 41,
    PGF_CAT_COMMAND_COMPLETE = 42,
    PGF_CAT_PARSE_COMPLETE = 43,
    PGF_CAT_BIND_COMPLETE = 44,
    PGF_CAT_CLOSE_COMPLETE = 45,
    PGF_CAT_EMPTY_QUERY = 46,
    PGF_CAT_NO_DATA = 47,
    PGF_CAT_PARAMETER_DESCRIPTION = 48,
    PGF_CAT_PORTAL_SUSPENDED = 49,
    PGF_CAT_NOTIFICATION = 50,
    PGF_CAT_FUNCTION_CALL_RESULT = 51
} pgf_category;

typedef enum pgf_phase {
    PGF_PHASE_INITIAL = 0,
    PGF_PHASE_NEGOTIATING = 1,
    PGF_PHASE_AUTHENTICATING = 2,
    PGF_PHASE_READY = 3,
    PGF_PHASE_CANCELLED = 4,
    PGF_PHASE_CLOSED = 5
} pgf_phase;

typedef enum pgf_ready_state {
    PGF_READY_UNKNOWN = 0,
    PGF_READY_IDLE = (int)'I',
    PGF_READY_IN_TRANSACTION = (int)'T',
    PGF_READY_FAILED_TRANSACTION = (int)'E'
} pgf_ready_state;

typedef enum pgf_copy_mode {
    PGF_COPY_NONE = 0,
    PGF_COPY_IN = 1,
    PGF_COPY_OUT = 2,
    PGF_COPY_BOTH = 3
} pgf_copy_mode;

typedef struct pgf_backend_key {
    bool valid;
    uint32_t pid;
    uint32_t secret; /* Big-endian first four secret bytes; legacy protocol 3.0 key. */
    uint8_t secret_bytes[PGF_BACKEND_SECRET_CAP];
    size_t secret_length;
} pgf_backend_key;

typedef struct pgf_protocol_error {
    bool present;
    char sqlstate[PGF_SQLSTATE_CAP];
    char severity[PGF_SEVERITY_CAP];
    char message[PGF_MESSAGE_CAP];
    bool has_position;
    uint64_t position;
    bool has_internal_position;
    uint64_t internal_position;
    bool has_line;
    uint32_t line;
    char file[PGF_FILE_CAP];
    char routine[PGF_ROUTINE_CAP];
} pgf_protocol_error;

typedef struct pgf_startup_info {
    bool seen;
    uint32_t protocol_version;
    char user[PGF_USER_CAP];
    char database[PGF_DATABASE_CAP];
    char replication[16];
} pgf_startup_info;

typedef struct pgf_counters {
    uint64_t bytes;
    uint64_t frames;
    uint64_t payload_bytes;
    uint64_t unknown_frames;
    uint64_t categories[PGF_CATEGORY_COUNT];
} pgf_counters;

typedef struct pgf_state {
    pgf_phase phase;
    pgf_ready_state ready;
    pgf_copy_mode copy;
    bool replication;
    bool auth_ok;
    uint32_t auth_type;
    uint8_t negotiation_byte;
    uint8_t copy_format;
    uint16_t copy_columns;
    bool copy_completing;
    bool copy_failed;

    pgf_backend_key backend_key;
    pgf_backend_key cancel_key;
    pgf_startup_info startup;
    pgf_protocol_error error;

    char server_version[PGF_NAME_CAP];
    char client_encoding[PGF_NAME_CAP];
    char last_statement[PGF_NAME_CAP];
    char last_portal[PGF_NAME_CAP];
    char last_object[PGF_NAME_CAP];
    char last_command[PGF_COMMAND_CAP];
    uint8_t last_object_kind;

    pgf_counters client;
    pgf_counters server;
} pgf_state;

typedef struct pgf_parse_error {
    bool valid;
    pgf_status code;
    pgf_direction direction;
    uint64_t offset;
    uint64_t frame_start;
    uint32_t frame_offset;
    uint32_t expected;
    uint32_t actual;
    char detail[160];
} pgf_parse_error;

typedef struct pgf_frame_info {
    pgf_direction direction;
    pgf_frame_kind kind;
    pgf_category category;
    uint8_t type;
    uint32_t length;
    uint32_t payload_length;
    uint64_t ordinal;
    uint64_t frame_offset;
    uint64_t payload_offset;
} pgf_frame_info;

typedef void (*pgf_frame_callback)(pgf_session *session,
                                    const pgf_frame_info *frame,
                                    void *user);

typedef void (*pgf_payload_callback)(pgf_session *session,
                                      const pgf_frame_info *frame,
                                      const uint8_t *data,
                                      size_t length,
                                      void *user);

size_t pgf_session_size(void);
pgf_session *pgf_session_new(void);
int pgf_session_init(pgf_session *session);
void pgf_session_free(pgf_session *session);
size_t pgf_session_state_bytes(void);

/*
 * The default client direction starts at a PostgreSQL connection: the first
 * bytes are a length-prefixed StartupMessage, SSL/GSS request, or Cancel
 * request. Set startup_style to false when feeding a capture that begins after
 * startup, where every client frame has its one-byte message type.
 */
void pgf_session_set_client_startup_mode(pgf_session *session,
                                         bool startup_style);

void pgf_session_set_callbacks(pgf_session *session,
                               pgf_frame_callback on_frame,
                               pgf_payload_callback on_payload,
                               void *user);

int pgf_session_feed(pgf_session *session,
                     pgf_direction direction,
                     const void *data,
                     size_t length);

int pgf_session_finish(pgf_session *session);
bool pgf_session_pending(const pgf_session *session, pgf_direction direction);

const pgf_state *pgf_session_state(const pgf_session *session);
const pgf_parse_error *pgf_session_error(const pgf_session *session);

const char *pgf_category_name(pgf_category category);
const char *pgf_status_name(int status);

#ifdef __cplusplus
}
#endif

#endif
