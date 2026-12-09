#ifndef IUTF8_H
#define IUTF8_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define IUTF8_API_VERSION 1
#define IUTF8_MAX_SEQUENCE_BYTES 4

enum iutf8_status {
    IUTF8_OK = 0,
    IUTF8_ERR_ARGUMENT = 1,
    IUTF8_ERR_CALLBACK = 2,
    IUTF8_ERR_NFC = 3
};

enum iutf8_bom_policy {
    IUTF8_BOM_STRIP_FIRST = 0,
    IUTF8_BOM_PASS_FIRST = 1
};

enum iutf8_event_type {
    IUTF8_EVENT_CODEPOINT = 1,
    IUTF8_EVENT_BOM = 2,
    IUTF8_EVENT_ERROR = 3
};

enum iutf8_error_code {
    IUTF8_ERROR_TRUNCATED = 1,
    IUTF8_ERROR_INVALID_LEAD = 2,
    IUTF8_ERROR_UNEXPECTED_CONTINUATION = 3,
    IUTF8_ERROR_BAD_CONTINUATION = 4,
    IUTF8_ERROR_OVERLONG = 5,
    IUTF8_ERROR_SURROGATE = 6,
    IUTF8_ERROR_OUT_OF_RANGE = 7
};

typedef struct iutf8_event {
    uint64_t offset;
    uint64_t end;
    uint64_t detected_offset;
    uint32_t codepoint;
    uint32_t type;
    uint32_t error_code;
    uint8_t bytes[IUTF8_MAX_SEQUENCE_BYTES];
    uint8_t byte_len;
    uint8_t reserved[3];
} iutf8_event;

typedef int (*iutf8_event_callback)(void *user_data, const iutf8_event *event);

typedef struct iutf8_decoder {
    uint64_t offset;
    uint64_t sequence_start;
    uint32_t accumulated;
    uint32_t pending_error;
    uint8_t raw[IUTF8_MAX_SEQUENCE_BYTES];
    uint8_t raw_len;
    uint8_t expected_len;
    uint8_t got_len;
    uint8_t state;
    uint8_t bom_policy;
    uint8_t bom_decision_done;
    uint8_t bom_candidate;
    uint8_t finished;
    uint8_t padding[2];
    uint64_t detected_offset;
} iutf8_decoder;

void iutf8_decoder_init(iutf8_decoder *decoder, int bom_policy);
int iutf8_decoder_feed(iutf8_decoder *decoder, const uint8_t *data, size_t length,
                       iutf8_event_callback callback, void *user_data);
int iutf8_decoder_finish(iutf8_decoder *decoder,
                         iutf8_event_callback callback, void *user_data);

size_t iutf8_utf8_encode(uint32_t codepoint, uint8_t output[IUTF8_MAX_SEQUENCE_BYTES]);
int iutf8_is_valid_scalar(uint32_t codepoint);
const char *iutf8_error_name(uint32_t error_code);
const char *iutf8_event_type_name(uint32_t event_type);

#ifdef __cplusplus
}
#endif

#endif
