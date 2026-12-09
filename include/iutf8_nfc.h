#ifndef IUTF8_NFC_H
#define IUTF8_NFC_H

#include "iutf8.h"

#ifdef __cplusplus
extern "C" {
#endif

#define IUTF8_NFC_PENDING_CAPACITY 4096

typedef struct iutf8_nfc iutf8_nfc;

typedef int (*iutf8_bytes_callback)(void *user_data, const uint8_t *data,
                                   size_t length);

typedef struct iutf8_nfc_options {
    iutf8_event_callback event_callback;
    void *event_user_data;
    iutf8_bytes_callback output_callback;
    void *output_user_data;
} iutf8_nfc_options;

int iutf8_nfc_create(const iutf8_nfc_options *options, iutf8_nfc **normalizer);
void iutf8_nfc_destroy(iutf8_nfc *normalizer);

iutf8_event_callback iutf8_nfc_event_callback(iutf8_nfc *normalizer);
int iutf8_nfc_event(void *user_data, const iutf8_event *event);
int iutf8_nfc_pump(iutf8_nfc *normalizer, int force_flush);
int iutf8_nfc_finish(iutf8_nfc *normalizer);

size_t iutf8_nfc_context_size(void);

#ifdef __cplusplus
}
#endif

#endif
