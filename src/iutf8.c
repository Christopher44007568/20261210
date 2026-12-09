#include "iutf8.h"

#include <string.h>

#define IUTF8_STATE_IDLE 0
#define IUTF8_STATE_PARTIAL 1

static int emit_event(iutf8_event_callback callback, void *user_data,
                      const iutf8_event *event) {
    return callback(user_data, event);
}

static void init_event(iutf8_event *event, uint32_t type, uint64_t offset,
                       uint64_t end, uint64_t detected_offset) {
    memset(event, 0, sizeof(*event));
    event->type = type;
    event->offset = offset;
    event->end = end;
    event->detected_offset = detected_offset;
}

static int emit_codepoint(iutf8_decoder *decoder, iutf8_event_callback callback,
                          void *user_data, uint32_t codepoint, uint64_t start,
                          uint64_t end) {
    (void)decoder;
    iutf8_event event;
    init_event(&event, IUTF8_EVENT_CODEPOINT, start, end, start);
    event.codepoint = codepoint;
    return emit_event(callback, user_data, &event);
}

static int emit_bom(iutf8_decoder *decoder, iutf8_event_callback callback,
                    void *user_data, uint64_t start, uint64_t end) {
    (void)decoder;
    iutf8_event event;
    init_event(&event, IUTF8_EVENT_BOM, start, end, start);
    event.codepoint = 0xFEFFU;
    return emit_event(callback, user_data, &event);
}

static int emit_error(iutf8_decoder *decoder, iutf8_event_callback callback,
                      void *user_data, uint32_t code, uint64_t start,
                      uint64_t end, uint64_t detected_offset,
                      const uint8_t *bytes, uint8_t length) {
    (void)decoder;
    iutf8_event event;
    init_event(&event, IUTF8_EVENT_ERROR, start, end, detected_offset);
    event.error_code = code;
    event.byte_len = length;
    if (length > IUTF8_MAX_SEQUENCE_BYTES) {
        length = IUTF8_MAX_SEQUENCE_BYTES;
        event.byte_len = length;
    }
    if (length != 0) {
        memcpy(event.bytes, bytes, length);
    }
    return emit_event(callback, user_data, &event);
}

static void reset_sequence(iutf8_decoder *decoder) {
    decoder->state = IUTF8_STATE_IDLE;
    decoder->sequence_start = 0;
    decoder->accumulated = 0;
    decoder->pending_error = 0;
    decoder->detected_offset = 0;
    decoder->raw_len = 0;
    decoder->got_len = 0;
    decoder->expected_len = 0;
    decoder->bom_candidate = 0;
    memset(decoder->raw, 0, sizeof(decoder->raw));
}

void iutf8_decoder_init(iutf8_decoder *decoder, int bom_policy) {
    if (decoder == NULL) {
        return;
    }
    memset(decoder, 0, sizeof(*decoder));
    decoder->bom_policy = (bom_policy == IUTF8_BOM_PASS_FIRST)
                              ? IUTF8_BOM_PASS_FIRST
                              : IUTF8_BOM_STRIP_FIRST;
    reset_sequence(decoder);
}

size_t iutf8_utf8_encode(uint32_t codepoint, uint8_t output[IUTF8_MAX_SEQUENCE_BYTES]) {
    if (!iutf8_is_valid_scalar(codepoint) || output == NULL) {
        return 0;
    }
    if (codepoint < 0x80U) {
        output[0] = (uint8_t)codepoint;
        return 1;
    }
    if (codepoint < 0x800U) {
        output[0] = (uint8_t)(0xC0U | (codepoint >> 6));
        output[1] = (uint8_t)(0x80U | (codepoint & 0x3FU));
        return 2;
    }
    if (codepoint < 0x10000U) {
        output[0] = (uint8_t)(0xE0U | (codepoint >> 12));
        output[1] = (uint8_t)(0x80U | ((codepoint >> 6) & 0x3FU));
        output[2] = (uint8_t)(0x80U | (codepoint & 0x3FU));
        return 3;
    }
    output[0] = (uint8_t)(0xF0U | (codepoint >> 18));
    output[1] = (uint8_t)(0x80U | ((codepoint >> 12) & 0x3FU));
    output[2] = (uint8_t)(0x80U | ((codepoint >> 6) & 0x3FU));
    output[3] = (uint8_t)(0x80U | (codepoint & 0x3FU));
    return 4;
}

int iutf8_is_valid_scalar(uint32_t codepoint) {
    return codepoint <= 0x10FFFFU &&
           (codepoint < 0xD800U || codepoint > 0xDFFFU);
}

const char *iutf8_error_name(uint32_t error_code) {
    switch (error_code) {
    case IUTF8_ERROR_TRUNCATED:
        return "truncated";
    case IUTF8_ERROR_INVALID_LEAD:
        return "invalid-lead";
    case IUTF8_ERROR_UNEXPECTED_CONTINUATION:
        return "unexpected-continuation";
    case IUTF8_ERROR_BAD_CONTINUATION:
        return "bad-continuation";
    case IUTF8_ERROR_OVERLONG:
        return "overlong";
    case IUTF8_ERROR_SURROGATE:
        return "surrogate";
    case IUTF8_ERROR_OUT_OF_RANGE:
        return "out-of-range";
    default:
        return "unknown";
    }
}

const char *iutf8_event_type_name(uint32_t event_type) {
    switch (event_type) {
    case IUTF8_EVENT_CODEPOINT:
        return "codepoint";
    case IUTF8_EVENT_BOM:
        return "bom";
    case IUTF8_EVENT_ERROR:
        return "error";
    default:
        return "unknown";
    }
}

static int handle_idle_byte(iutf8_decoder *decoder, uint8_t byte,
                            uint64_t position, iutf8_event_callback callback,
                            void *user_data);

static int is_continuation_byte(uint8_t byte) {
    return byte >= 0x80U && byte <= 0xBFU;
}

static int fast_valid_sequence(const uint8_t *data, size_t remaining,
                               uint32_t *codepoint_out,
                               size_t *length_out) {
    uint8_t lead = data[0];
    if (lead < 0x80U) {
        *codepoint_out = lead;
        *length_out = 1;
        return 1;
    }
    if (lead < 0xC2U || lead > 0xF4U || remaining < 2U) {
        return 0;
    }

    size_t sequence_length = lead < 0xE0U ? 2U : (lead < 0xF0U ? 3U : 4U);
    if (remaining < sequence_length || !is_continuation_byte(data[1])) {
        return 0;
    }

    uint32_t codepoint;
    uint8_t second = data[1];
    if (sequence_length == 2U) {
        codepoint = ((uint32_t)(lead & 0x1FU) << 6) |
                    (uint32_t)(second & 0x3FU);
        *codepoint_out = codepoint;
        *length_out = 2;
        return 1;
    }

    uint8_t third = data[2];
    if (!is_continuation_byte(third)) {
        return 0;
    }
    if ((lead == 0xE0U && second < 0xA0U) ||
        (lead == 0xEDU && second >= 0xA0U)) {
        return 0;
    }

    codepoint = ((uint32_t)(lead & 0x0FU) << 12) |
                ((uint32_t)(second & 0x3FU) << 6) |
                (uint32_t)(third & 0x3FU);
    if (sequence_length == 3U) {
        *codepoint_out = codepoint;
        *length_out = 3;
        return 1;
    }

    uint8_t fourth = data[3];
    if (!is_continuation_byte(fourth)) {
        return 0;
    }
    if ((lead == 0xF0U && second < 0x90U) ||
        (lead == 0xF4U && second > 0x8FU)) {
        return 0;
    }
    codepoint = ((uint32_t)(lead & 0x07U) << 18) |
                ((uint32_t)(second & 0x3FU) << 12) |
                ((uint32_t)(third & 0x3FU) << 6) |
                (uint32_t)(fourth & 0x3FU);
    *codepoint_out = codepoint;
    *length_out = 4;
    return 1;
}

static int complete_sequence(iutf8_decoder *decoder,
                             iutf8_event_callback callback, void *user_data) {
    uint64_t start = decoder->sequence_start;
    uint64_t end = decoder->offset;
    uint8_t length = decoder->raw_len;
    uint32_t error_code = decoder->pending_error;
    uint64_t detected = decoder->detected_offset;
    uint8_t raw[IUTF8_MAX_SEQUENCE_BYTES];
    uint8_t bom_candidate = decoder->bom_candidate;
    uint32_t codepoint = decoder->accumulated;
    int bom_pass = decoder->bom_policy == IUTF8_BOM_PASS_FIRST;

    memcpy(raw, decoder->raw, sizeof(raw));
    reset_sequence(decoder);

    if (error_code != 0) {
        if (detected == 0) {
            detected = start;
        }
        return emit_error(decoder, callback, user_data, error_code, start, end,
                           detected, raw, length);
    }

    if (bom_candidate && length == 3 && raw[0] == 0xEFU &&
        raw[1] == 0xBBU && raw[2] == 0xBFU && codepoint == 0xFEFFU) {
        if (bom_pass) {
            return emit_codepoint(decoder, callback, user_data, codepoint,
                                  start, end);
        }
        return emit_bom(decoder, callback, user_data, start, end);
    }

    if (!iutf8_is_valid_scalar(codepoint)) {
        return emit_error(decoder, callback, user_data,
                          IUTF8_ERROR_OUT_OF_RANGE, start, end, start, raw,
                          length);
    }
    return emit_codepoint(decoder, callback, user_data, codepoint, start, end);
}

static int handle_partial_byte(iutf8_decoder *decoder, uint8_t byte,
                               uint64_t position, iutf8_event_callback callback,
                               void *user_data) {
    if (byte >= 0x80U && byte <= 0xBFU) {
        if (decoder->raw_len < IUTF8_MAX_SEQUENCE_BYTES) {
            decoder->raw[decoder->raw_len] = byte;
        }
        decoder->raw_len++;
        decoder->got_len++;
        decoder->accumulated =
            (decoder->accumulated << 6) | (uint32_t)(byte & 0x3FU);

        if (decoder->got_len == 2U) {
            uint8_t lead = decoder->raw[0];
            uint32_t code = 0;
            if (lead == 0xE0U && byte < 0xA0U) {
                code = IUTF8_ERROR_OVERLONG;
            } else if (lead == 0xEDU && byte >= 0xA0U) {
                code = IUTF8_ERROR_SURROGATE;
            } else if (lead == 0xF0U && byte < 0x90U) {
                code = IUTF8_ERROR_OVERLONG;
            } else if (lead == 0xF4U && byte > 0x8FU) {
                code = IUTF8_ERROR_OUT_OF_RANGE;
            }
            if (code != 0) {
                decoder->pending_error = code;
                decoder->detected_offset = position;
            }
        }

        if (decoder->got_len < decoder->expected_len) {
            return IUTF8_OK;
        }
        return complete_sequence(decoder, callback, user_data);
    }

    uint64_t start = decoder->sequence_start;
    uint64_t end = position;
    uint64_t detected = decoder->detected_offset;
    uint32_t code = decoder->pending_error;
    uint8_t raw[IUTF8_MAX_SEQUENCE_BYTES];
    uint8_t length = decoder->raw_len;
    memcpy(raw, decoder->raw, sizeof(raw));

    if (code == 0) {
        code = IUTF8_ERROR_BAD_CONTINUATION;
        detected = position;
    } else if (detected == 0) {
        detected = start;
    }

    reset_sequence(decoder);
    int result = emit_error(decoder, callback, user_data, code, start, end,
                            detected, raw, length);
    if (result != IUTF8_OK) {
        return result;
    }
    return handle_idle_byte(decoder, byte, position, callback, user_data);
}

static int handle_idle_byte(iutf8_decoder *decoder, uint8_t byte,
                            uint64_t position, iutf8_event_callback callback,
                            void *user_data) {
    if (!decoder->bom_decision_done) {
        decoder->bom_decision_done = 1;
        if (byte == 0xEFU) {
            decoder->bom_candidate = 1;
        }
    }

    if (byte < 0x80U) {
        return emit_codepoint(decoder, callback, user_data, byte, position,
                              position + 1U);
    }

    if (byte <= 0xBFU) {
        return emit_error(decoder, callback, user_data,
                           IUTF8_ERROR_UNEXPECTED_CONTINUATION, position,
                           position + 1U, position, &byte, 1);
    }

    if (byte >= 0xF5U) {
        uint32_t code = (byte <= 0xF7U) ? IUTF8_ERROR_OUT_OF_RANGE
                                        : IUTF8_ERROR_INVALID_LEAD;
        return emit_error(decoder, callback, user_data, code, position,
                           position + 1U, position, &byte, 1);
    }

    uint8_t expected_length;
    uint32_t initial_value;
    uint32_t pending_error = 0;

    if (byte <= 0xC1U) {
        expected_length = 2;
        initial_value = (uint32_t)(byte & 0x1FU);
        pending_error = IUTF8_ERROR_OVERLONG;
        decoder->detected_offset = position;
    } else if (byte <= 0xDFU) {
        expected_length = 2;
        initial_value = (uint32_t)(byte & 0x1FU);
    } else if (byte <= 0xEFU) {
        expected_length = 3;
        initial_value = (uint32_t)(byte & 0x0FU);
    } else {
        expected_length = 4;
        initial_value = (uint32_t)(byte & 0x07U);
    }

    decoder->state = IUTF8_STATE_PARTIAL;
    decoder->sequence_start = position;
    decoder->offset = position + 1U;
    decoder->accumulated = initial_value;
    decoder->pending_error = pending_error;
    decoder->raw[0] = byte;
    decoder->raw_len = 1;
    decoder->got_len = 1;
    decoder->expected_len = expected_length;
    return IUTF8_OK;
}

int iutf8_decoder_feed(iutf8_decoder *decoder, const uint8_t *data,
                       size_t length, iutf8_event_callback callback,
                       void *user_data) {
    if (decoder == NULL || callback == NULL || decoder->finished) {
        return IUTF8_ERR_ARGUMENT;
    }
    if (length != 0 && data == NULL) {
        return IUTF8_ERR_ARGUMENT;
    }

    size_t index = 0;
    uint64_t base_offset = decoder->offset;
    if (decoder->state == IUTF8_STATE_IDLE) {
        while (index < length && decoder->bom_decision_done) {
            uint32_t codepoint;
            size_t sequence_length;
            if (!fast_valid_sequence(data + index, length - index, &codepoint,
                                     &sequence_length)) {
                break;
            }
            uint64_t start = base_offset + index;
            int result = emit_codepoint(decoder, callback, user_data, codepoint,
                                       start, start + sequence_length);
            if (result != IUTF8_OK) {
                return result;
            }
            index += sequence_length;
            decoder->offset = base_offset + index;
        }
    }

    for (; index < length; ++index) {
        uint8_t byte = data[index];
        uint64_t position = decoder->offset++;
        int result;
        if (decoder->state == IUTF8_STATE_PARTIAL) {
            result = handle_partial_byte(decoder, byte, position, callback,
                                         user_data);
        } else {
            result = handle_idle_byte(decoder, byte, position, callback,
                                      user_data);
        }
        if (result != IUTF8_OK) {
            return result;
        }
    }
    return IUTF8_OK;
}

int iutf8_decoder_finish(iutf8_decoder *decoder,
                         iutf8_event_callback callback, void *user_data) {
    if (decoder == NULL || callback == NULL) {
        return IUTF8_ERR_ARGUMENT;
    }
    if (decoder->state == IUTF8_STATE_PARTIAL) {
        uint64_t start = decoder->sequence_start;
        uint64_t end = decoder->offset;
        uint64_t detected = decoder->detected_offset;
        uint32_t code = decoder->pending_error;
        uint8_t raw[IUTF8_MAX_SEQUENCE_BYTES];
        uint8_t length = decoder->raw_len;
        memcpy(raw, decoder->raw, sizeof(raw));

        if (code == 0) {
            code = IUTF8_ERROR_TRUNCATED;
            detected = end;
        } else if (detected == 0) {
            detected = start;
        }

        reset_sequence(decoder);
        int result = emit_error(decoder, callback, user_data, code, start, end,
                                detected, raw, length);
        if (result != IUTF8_OK) {
            return result;
        }
    }
    decoder->finished = 1;
    return IUTF8_OK;
}
