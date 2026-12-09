#include "iutf8_nfc.h"

#include <stdlib.h>
#include <string.h>

typedef int iutf8_icu_error;
typedef int iutf8_icu_bool;
typedef int32_t iutf8_icu_char32;
typedef uint16_t iutf8_icu_char16;

typedef struct iutf8_icu_normalizer iutf8_icu_normalizer;

extern iutf8_icu_normalizer *
unorm2_getNFCInstance_74(iutf8_icu_error *error_code);

extern int32_t unorm2_normalize_74(const iutf8_icu_normalizer *normalizer,
                                   const iutf8_icu_char16 *source,
                                   int32_t source_length,
                                   iutf8_icu_char16 *destination,
                                   int32_t destination_capacity,
                                   iutf8_icu_error *error_code);

extern iutf8_icu_bool
unorm2_hasBoundaryBefore_74(const iutf8_icu_normalizer *normalizer,
                            iutf8_icu_char32 codepoint,
                            iutf8_icu_error *error_code);

extern iutf8_icu_bool
unorm2_hasBoundaryAfter_74(const iutf8_icu_normalizer *normalizer,
                             iutf8_icu_char32 codepoint,
                             iutf8_icu_error *error_code);

struct iutf8_nfc {
    iutf8_event_callback event_callback;
    void *event_user_data;
    iutf8_bytes_callback output_callback;
    void *output_user_data;
    iutf8_icu_normalizer *normalizer;
    uint32_t codepoints[IUTF8_NFC_PENDING_CAPACITY];
    size_t count;
    int failed;
};

size_t iutf8_nfc_context_size(void) {
    return sizeof(iutf8_nfc);
}

int iutf8_nfc_create(const iutf8_nfc_options *options, iutf8_nfc **normalizer_out) {
    if (options == NULL || normalizer_out == NULL || options->output_callback == NULL) {
        return IUTF8_ERR_ARGUMENT;
    }

    iutf8_icu_error error = 0;
    iutf8_icu_normalizer *icu = unorm2_getNFCInstance_74(&error);
    if (error != 0 || icu == NULL) {
        return IUTF8_ERR_NFC;
    }

    iutf8_nfc *normalizer = calloc(1, sizeof(*normalizer));
    if (normalizer == NULL) {
        return IUTF8_ERR_NFC;
    }
    normalizer->event_callback = options->event_callback;
    normalizer->event_user_data = options->event_user_data;
    normalizer->output_callback = options->output_callback;
    normalizer->output_user_data = options->output_user_data;
    normalizer->normalizer = icu;
    *normalizer_out = normalizer;
    return IUTF8_OK;
}

void iutf8_nfc_destroy(iutf8_nfc *normalizer) {
    free(normalizer);
}

iutf8_event_callback iutf8_nfc_event_callback(iutf8_nfc *normalizer) {
    return normalizer == NULL ? NULL : iutf8_nfc_event;
}

static void append_utf16(uint32_t codepoint, iutf8_icu_char16 *output,
                         size_t *length) {
    if (codepoint > 0xFFFFU) {
        uint32_t value = codepoint - 0x10000U;
        output[(*length)++] = (iutf8_icu_char16)(0xD800U + (value >> 10));
        output[(*length)++] = (iutf8_icu_char16)(0xDC00U + (value & 0x3FFU));
    } else {
        output[(*length)++] = (iutf8_icu_char16)codepoint;
    }
}

static int boundary_before(iutf8_nfc *normalizer, uint32_t codepoint) {
    iutf8_icu_error error = 0;
    return unorm2_hasBoundaryBefore_74(normalizer->normalizer,
                                       (iutf8_icu_char32)codepoint, &error) &&
           error == 0;
}

static int boundary_after(iutf8_nfc *normalizer, uint32_t codepoint) {
    iutf8_icu_error error = 0;
    return unorm2_hasBoundaryAfter_74(normalizer->normalizer,
                                      (iutf8_icu_char32)codepoint, &error) &&
           error == 0;
}

static int emit_normalized(iutf8_nfc *normalizer, const uint32_t *codepoints,
                           size_t count) {
    size_t source_capacity = count * 2U;
    iutf8_icu_char16 *source = malloc(source_capacity * sizeof(*source));
    if (source == NULL) {
        return IUTF8_ERR_NFC;
    }

    size_t source_length = 0;
    for (size_t index = 0; index < count; ++index) {
        append_utf16(codepoints[index], source, &source_length);
    }

    int32_t destination_capacity = (int32_t)(count * 6U + 16U);
    iutf8_icu_char16 *destination =
        malloc((size_t)destination_capacity * sizeof(*destination));
    if (destination == NULL) {
        free(source);
        return IUTF8_ERR_NFC;
    }

    iutf8_icu_error error = 0;
    int32_t normalized_length = unorm2_normalize_74(
        normalizer->normalizer, source, (int32_t)source_length, destination,
        destination_capacity, &error);
    free(source);

    if (error != 0 || normalized_length < 0 ||
        normalized_length > destination_capacity) {
        free(destination);
        normalizer->failed = 1;
        return IUTF8_ERR_NFC;
    }

    uint8_t *utf8 = malloc((size_t)normalized_length * 4U + 1U);
    if (utf8 == NULL) {
        free(destination);
        return IUTF8_ERR_NFC;
    }

    size_t output_length = 0;
    for (int32_t index = 0; index < normalized_length; ++index) {
        uint32_t codepoint = destination[index];
        if (codepoint >= 0xD800U && codepoint <= 0xDBFFU &&
            index + 1 < normalized_length) {
            uint16_t low = destination[index + 1];
            if (low >= 0xDC00U && low <= 0xDFFFU) {
                codepoint = 0x10000U +
                            (((codepoint - 0xD800U) << 10) |
                             (low - 0xDC00U));
                ++index;
            }
        }
        uint8_t encoded[4];
        size_t encoded_length = iutf8_utf8_encode(codepoint, encoded);
        if (encoded_length == 0) {
            free(utf8);
            free(destination);
            normalizer->failed = 1;
            return IUTF8_ERR_NFC;
        }
        memcpy(utf8 + output_length, encoded, encoded_length);
        output_length += encoded_length;
    }
    free(destination);

    int result = normalizer->output_callback(normalizer->output_user_data, utf8,
                                            output_length);
    free(utf8);
    if (result != IUTF8_OK) {
        normalizer->failed = 1;
    }
    return result;
}

int iutf8_nfc_pump(iutf8_nfc *normalizer, int force_flush) {
    if (normalizer == NULL || normalizer->failed) {
        return IUTF8_ERR_NFC;
    }
    if (normalizer->count == 0) {
        return IUTF8_OK;
    }

    size_t cut = normalizer->count;
    if (!force_flush) {
        cut = 0;
        if (boundary_after(normalizer, normalizer->codepoints[normalizer->count - 1])) {
            cut = normalizer->count;
        } else {
            for (size_t index = normalizer->count - 1; index >= 1; --index) {
                if (boundary_before(normalizer, normalizer->codepoints[index])) {
                    cut = index;
                    break;
                }
            }
        }
    }

    if (cut == 0) {
        return IUTF8_OK;
    }

    int result = emit_normalized(normalizer, normalizer->codepoints, cut);
    if (result != IUTF8_OK) {
        return result;
    }

    size_t remaining = normalizer->count - cut;
    if (remaining != 0) {
        memmove(normalizer->codepoints, normalizer->codepoints + cut,
                remaining * sizeof(normalizer->codepoints[0]));
    }
    normalizer->count = remaining;
    return IUTF8_OK;
}

int iutf8_nfc_finish(iutf8_nfc *normalizer) {
    return iutf8_nfc_pump(normalizer, 1);
}

static int append_codepoint(iutf8_nfc *normalizer, uint32_t codepoint) {
    if (normalizer->count == IUTF8_NFC_PENDING_CAPACITY) {
        int result = iutf8_nfc_pump(normalizer, 0);
        if (result != IUTF8_OK) {
            return result;
        }
        if (normalizer->count == IUTF8_NFC_PENDING_CAPACITY) {
            normalizer->failed = 1;
            return IUTF8_ERR_NFC;
        }
    }
    normalizer->codepoints[normalizer->count++] = codepoint;
    return IUTF8_OK;
}

int iutf8_nfc_event(void *user_data, const iutf8_event *event) {
    iutf8_nfc *normalizer = user_data;
    if (normalizer == NULL || event == NULL || normalizer->failed) {
        return IUTF8_ERR_NFC;
    }

    if (normalizer->event_callback != NULL) {
        int result = normalizer->event_callback(normalizer->event_user_data, event);
        if (result != IUTF8_OK) {
            return result;
        }
    }

    if (event->type == IUTF8_EVENT_CODEPOINT) {
        return append_codepoint(normalizer, event->codepoint);
    }
    if (event->type == IUTF8_EVENT_ERROR) {
        return iutf8_nfc_pump(normalizer, 1);
    }
    return IUTF8_OK;
}
